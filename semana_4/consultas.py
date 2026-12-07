"""Resumen, contexto y referencias de una captura de simulación."""
import hashlib
import json
import re
from collections import defaultdict
from itertools import chain, islice
from pathlib import Path

from semana_3.consultas import CURSOR, DETAIL_LIMIT, PAGE_LIMIT, SCHEMA_VERSION
from semana_3.consultas import RunIndex as QueryIndex
from semana_3.consultas import make_filter, warning
from semana_3.parser import LOG_TIME, NATIVE_SOURCE, time_value
from semana_4.resumen import METADATA_TEXT_LIMIT, bounded_detail, correlation_visibility
from semana_4.resumen import describe_result, reference, summarize_events

CONTEXT_LIMIT = 32
LINE_TEXT_LIMIT = 500
EVENT_ID = re.compile(r"E:(R-[a-f0-9]{32}):F[0-9]{4,}:[1-9][0-9]*")
SEGMENT = r"[A-Za-z_][A-Za-z_0-9$]*(?:\[[0-9]+(?::[0-9]+)?\])*"
PATH = rf"(?:{SEGMENT}(?:\.{SEGMENT})+|/?{SEGMENT}(?:/{SEGMENT})+)"
SIGNAL_PATH = re.compile(PATH)
SIGNAL_LABEL = re.compile(rf"(?<![\w./-])(?i:signal(?:_path)?)\s*[:=]\s*"
                          rf"(?P<quote>['\"]?)(?P<path>{PATH})(?P=quote)"
                          r"(?=$|[\s,;:)\]}]|[.!?](?=\s|$))")
PATH_LIMIT = 256
READ_ERRORS = (OSError, ValueError, KeyError, TypeError, RuntimeError)


def _source_location(event, text=""):
    explicit = NATIVE_SOURCE.search(text) if text else None
    if explicit:
        source, line = explicit[1] or explicit[2], int(explicit[3])
    elif event is not None and "source_file" in event:
        source, line = event["source_file"], event["source_line"]
    else:
        return {}
    return dict(source_file=source[:METADATA_TEXT_LIMIT], source_line=line,
                source_file_truncated=len(source) > METADATA_TEXT_LIMIT)


def _signal_occurrences(row, event):
    if row.get("decoding_lossy"):
        return
    text = row["texto_original"]
    matches = SIGNAL_LABEL.finditer(text)
    first = next(matches, None)
    if first is None:
        return
    explicit_time = LOG_TIME.search(text)
    time = event["time"] if event else None
    if explicit_time:
        time = time_value(explicit_time[1])
    source = _source_location(event, text)
    for match in chain((first,), matches):
        path = match["path"]
        if len(path) > PATH_LIMIT or (event is not None and path == event["component"]):
            continue
        yield dict(signal_path=path, file_id=row["file_id"], log_file=row["log_file"],
                   log_line_start=row["log_line_start"], log_line_end=row["log_line_end"],
                   line_event_id=row["event_id"], event_id=event["event_id"] if event else None,
                   column=match.start("path") + 1, time=dict(time) if time else None, **source)


def _context_line(row):
    text = row["texto_original"]
    return dict(file_id=row["file_id"], log_file=row["log_file"], line_event_id=row["event_id"],
                log_line_start=row["log_line_start"], log_line_end=row["log_line_end"],
                texto_original=text[:LINE_TEXT_LIMIT], text_truncated=len(text) > LINE_TEXT_LIMIT,
                decoding_lossy=bool(row.get("decoding_lossy")))


class RunIndex(QueryIndex):
    """Reutiliza una captura para las consultas de las semanas 3 y 4."""

    def __init__(self, run_id, *, storage):
        super().__init__(run_id, storage=storage)
        self._storage = Path(storage).resolve()
        self._events_by_id = {event["event_id"]: event for event in self.events}
        self._events_by_file = defaultdict(list)
        for event in self.events:
            self._events_by_file[event["file_id"]].append(event)

    def get_log_summary(self, scope=None):
        operation = "get_log_summary"
        count = self.count_events(scope)
        count["query"]["operation"] = operation
        if count["data"] is None:
            return count
        _, matches = make_filter(count["query"]["filters"])
        selected = [event for event in self.events if matches(event)]
        counts = count["data"]
        result = describe_result(counts.pop("functional_result"), count["warnings"])
        count["data"] = dict(counts=counts, functional_result=result,
                             correlation=correlation_visibility(self.events), **summarize_events(selected))
        return count

    def _validate_event_id(self, value):
        match = EVENT_ID.fullmatch(value) if isinstance(value, str) else None
        if match is None:
            raise ValueError("Identificador de evento inválido.")
        if self.run_id is not None and match[1] != self.run_id:
            raise ValueError("El evento pertenece a otra corrida.")

    def _diagnostic(self, operation, status, code, message, **parameters):
        response = self._response(operation, None, **parameters)
        response["status"] = status
        response["warnings"].append(warning(code, message))
        return response

    def _event_missing(self, operation, **parameters):
        return self._diagnostic(operation, "not_found", "event_not_found",
                                "El evento no está en el índice de la corrida.", **parameters)

    def _unreadable_records(self, operation, **parameters):
        return self._diagnostic(operation, "partial", "unreadable_capture",
                                "No se pudieron leer los registros físicos de la captura.", **parameters)

    def _rows(self, file, start=1, end=None):
        records = file["records"]
        if not records:
            return
        capture = self._storage / self.run_id
        if capture.resolve().parent != self._storage:
            raise ValueError("La ruta de la captura sale del almacenamiento configurado.")
        stop = file["line_count"] if end is None else end
        line = start - 1
        with self._member(capture, records).open(encoding="utf-8") as source:
            raw_rows = islice(source, line, stop) if end is not None else source
            for line, raw in enumerate(raw_rows, start):
                row = json.loads(raw)
                if (row["event_id"] != f'{self.run_id}:{file["file_id"]}:{line}'
                        or row["file_id"] != file["file_id"] or row["log_file"] != file["log_file"]
                        or row["log_line_start"] != line or row["log_line_end"] != line
                        or not isinstance(row["texto_original"], str)):
                    raise ValueError("Referencia física inesperada.")
                yield row
        if line != stop:
            raise ValueError("El número de líneas no coincide con lo esperado.")

    def _rows_with_events(self, file, start=1, end=None):
        events = iter(self._events_by_file.get(file["file_id"], ()))
        event = next(events, None)
        for row in self._rows(file, start, end):
            line = row["log_line_start"]
            while event is not None and event["log_line_end"] < line:
                event = next(events, None)
            yield row, event if event is not None and event["log_line_start"] <= line else None

    def get_event_context(self, event_id, before=5, after=5):
        operation = "get_event_context"
        parameters = dict(event_id=event_id, before=before, after=after)
        try:
            self._validate_event_id(event_id)
            if any(type(size) is not int or not 0 <= size <= CONTEXT_LIMIT for size in (before, after)):
                raise ValueError(f"before y after deben ser enteros entre 0 y {CONTEXT_LIMIT}.")
        except ValueError as exc:
            return self._response(operation, None, error=exc)
        if self.functional_result is None:
            return self._response(operation, None, **parameters)
        event = self._events_by_id.get(event_id)
        if event is None:
            return self._event_missing(operation, **parameters)

        file = next(item for item in self.provenance if item["file_id"] == event["file_id"])
        start = max(1, event["log_line_start"] - before)
        end = min(file["line_count"], event["log_line_end"] + after)
        lines, signals = [], []
        signal_total = 0
        try:
            for row, related_event in self._rows_with_events(file, start, end):
                lines.append(_context_line(row))
                for occurrence in _signal_occurrences(row, related_event):
                    signal_total += 1
                    if len(signals) < PAGE_LIMIT:
                        signals.append(occurrence)
        except READ_ERRORS:
            return self._unreadable_records(operation, **parameters)

        neighbors = [other for other in self._events_by_file[event["file_id"]] if other is not event
                     and other["log_line_start"] <= end and other["log_line_end"] >= start]
        # Conserva los vecinos más cercanos, presentados en orden físico.
        neighbors.sort(key=lambda other: max(other["log_line_start"] - event["log_line_end"],
                                             event["log_line_start"] - other["log_line_end"]))
        sample = sorted(neighbors[:DETAIL_LIMIT], key=lambda other: other["log_line_start"])
        locations = [dict(reference(other), **_source_location(other)) for other in [event, *sample]
                     if _source_location(other)]
        data = dict(event=bounded_detail(event), lines=lines,
                    neighboring_events=[bounded_detail(other) for other in sample],
                    neighboring_events_total=len(neighbors),
                    references=dict(source_locations=locations, signal_refs=signals, signal_refs_total=signal_total))
        return self._response(operation, None, data=data, **parameters)

    def _signal_matches(self, event, signal_path):
        for file in self.provenance:
            if event is not None and event["file_id"] != file["file_id"]:
                continue
            start, end = (event["log_line_start"], event["log_line_end"]) if event else (1, None)
            for row, related_event in self._rows_with_events(file, start, end):
                for occurrence in _signal_occurrences(row, related_event):
                    if signal_path is None or occurrence["signal_path"] == signal_path:
                        yield occurrence

    def get_signal_refs(self, event_id=None, signal_path=None, *, limit=20, cursor=None):
        operation = "get_signal_refs"
        parameters = dict(event_id=event_id, signal_path=signal_path, limit=limit, cursor=cursor)
        try:
            if (event_id is None) == (signal_path is None):
                raise ValueError("Indica exactamente uno de event_id o signal_path.")
            if event_id is not None:
                self._validate_event_id(event_id)
            elif (not isinstance(signal_path, str) or len(signal_path) > PATH_LIMIT
                  or not SIGNAL_PATH.fullmatch(signal_path)):
                raise ValueError("signal_path debe ser una ruta jerárquica válida.")
            if type(limit) is not int or not 1 <= limit <= PAGE_LIMIT:
                raise ValueError(f"limit debe ser un entero entre 1 y {PAGE_LIMIT}.")
            scope = json.dumps([SCHEMA_VERSION, operation, self.run_id, event_id, signal_path], ensure_ascii=True)
            fingerprint = hashlib.sha256(scope.encode("ascii")).hexdigest()
            offset = 0
            if cursor is not None:
                token = CURSOR.fullmatch(cursor) if isinstance(cursor, str) else None
                if not token or token[1] != fingerprint:
                    raise ValueError("Cursor inválido para esta corrida y este selector.")
                offset = int(token[2])
        except ValueError as exc:
            return self._response(operation, None, error=exc)
        if self.functional_result is None:
            return self._response(operation, None, **parameters)
        event = self._events_by_id.get(event_id)
        if event_id is not None and event is None:
            return self._event_missing(operation, **parameters)

        total = 0
        occurrences = []
        through = offset + limit
        try:
            for total, occurrence in enumerate(self._signal_matches(event, signal_path), 1):
                if offset < total <= through:
                    occurrences.append(occurrence)
        except READ_ERRORS:
            return self._unreadable_records(operation, **parameters)
        if offset and offset >= total:
            return self._response(operation, None, error="Cursor fuera del resultado.")
        data = dict(status="observado" if total else "no_observado", total_matches=total,
                    occurrences=occurrences, next_cursor=f"{fingerprint}.{through}" if through < total else None)
        return self._response(operation, None, data=data, **parameters)


def get_log_summary(run_id, scope=None, *, storage):
    return RunIndex(run_id, storage=storage).get_log_summary(scope)


def get_event_context(run_id, event_id, before=5, after=5, *, storage):
    return RunIndex(run_id, storage=storage).get_event_context(event_id, before, after)


def get_signal_refs(run_id, event_id=None, signal_path=None, *, storage, limit=20, cursor=None):
    return RunIndex(run_id, storage=storage).get_signal_refs(event_id, signal_path, limit=limit, cursor=cursor)
