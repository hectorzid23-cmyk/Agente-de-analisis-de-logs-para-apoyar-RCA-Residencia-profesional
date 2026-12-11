"""Comparación de corridas y propuestas de instrumentación para el RCA."""
import hashlib
import json
import re
from copy import deepcopy

from semana_3.consultas import CURSOR, PAGE_LIMIT, SCHEMA_VERSION, make_filter, warning
from semana_4.consultas import READ_ERRORS
from semana_5.consultas import RunIndex as QueryIndex
from semana_6.comparacion import compare, count_deltas, summarize
from semana_6.instrumentacion import suggest

COMPARE = "compare_runs"
SUGGEST = "suggest_instrumentation"
QUESTION_LIMIT = 500


def _comparison_response(base, new, filters, **parameters):
    response = new._response(COMPARE, filters, base_run_id=base.run_id, new_run_id=new.run_id, **parameters)
    response["warnings"] = []
    response["provenance"] = []
    for side, index in (("base", base), ("new", new)):
        for name in ("warnings", "provenance"):
            response[name].extend(dict(deepcopy(item), run_id=index.run_id, side=side) for item in getattr(index, name))
        if index.status == "partial":
            response["warnings"].append(warning(
                "partial_capture", "Una captura parcial puede omitir eventos. Las diferencias describen lo observado.",
                run_id=index.run_id, side=side))
    response["status"] = next(status for status in ("invalid_input", "not_found", "partial", "ok")
                              if status in (base.status, new.status))
    return response


def _invalid_comparison(response, error):
    response["status"] = "invalid_input"
    response["warnings"].append(warning("invalid_query", str(error)))
    return response


class RunIndex(QueryIndex):
    """Índice reutilizable, con la corrida actual como base de comparación."""

    def compare_runs(self, new_run_id, filters=None, *, limit=20, cursor=None):
        new = self if self.run_id == new_run_id else QueryIndex(new_run_id, storage=self._storage)
        response = _comparison_response(self, new, None)
        try:
            normalized, matches = make_filter(filters)
            if type(limit) is not int or not 1 <= limit <= PAGE_LIMIT:
                raise ValueError(f"limit debe ser un entero entre 1 y {PAGE_LIMIT}.")
            scope = json.dumps([SCHEMA_VERSION, COMPARE, self.run_id, new.run_id, normalized],
                               sort_keys=True, ensure_ascii=True)
            fingerprint = hashlib.sha256(scope.encode("ascii")).hexdigest()
            offset = 0
            if cursor is not None:
                token = CURSOR.fullmatch(cursor) if isinstance(cursor, str) else None
                if not token or token[1] != fingerprint:
                    raise ValueError("Cursor inválido para estas corridas y filtros.")
                offset = int(token[2])
        except (ValueError, re.error) as exc:
            return _invalid_comparison(response, exc)
        response["query"].update(filters=normalized, limit=limit, cursor=cursor)
        if self.functional_result is None or new.functional_result is None:
            return response

        try:
            base_info, new_info = summarize(self, normalized), summarize(new, normalized)
            data = compare(self, new, matches, offset, limit)
        except READ_ERRORS:
            response["status"] = "partial"
            response["warnings"].append(warning("unreadable_capture", "No se pudieron recuperar ambas capturas completas."))
            return response
        for key, name in (("test_name", "El nombre del test"), ("seed", "La semilla")):
            if base_info[key] != new_info[key]:
                response["warnings"].append(warning(key + "_changed", f"{name} difiere entre capturas o falta en una de ellas.",
                                                    before=base_info[key], after=new_info[key]))
        if offset and offset >= data["total_matches"]:
            return _invalid_comparison(response, "Cursor fuera del resultado.")
        through = offset + limit
        data.update(base=base_info, new=new_info,
                    count_deltas=count_deltas(base_info["counts"], new_info["counts"]),
                    next_cursor=f"{fingerprint}.{through}" if through < data["total_matches"] else None)
        response["data"] = deepcopy(data)
        return response

    def suggest_instrumentation(self, event_id, question):
        try:
            self._validate_event_id(event_id)
            if not isinstance(question, str) or not question.strip() or len(question) > QUESTION_LIMIT:
                raise ValueError(f"La pregunta debe contener entre 1 y {QUESTION_LIMIT} caracteres de texto.")
        except ValueError as exc:
            return self._response(SUGGEST, None, error=exc)
        parameters = dict(event_id=event_id, question=question)
        if self.functional_result is None:
            return self._response(SUGGEST, None, **parameters)
        event = self._events_by_id.get(event_id)
        if event is None:
            return self._event_missing(SUGGEST, **parameters)
        context = self.get_event_context(event_id)
        if context["data"] is None:
            return self._unreadable_records(SUGGEST, **parameters)
        try:
            result = suggest(self, event, question, context["data"], self._signal_matches(event, None))
        except READ_ERRORS:
            return self._unreadable_records(SUGGEST, **parameters)
        return self._response(SUGGEST, None, data=deepcopy(result), **parameters)


def compare_runs(base_run_id, new_run_id, filters=None, *, storage, limit=20, cursor=None):
    return RunIndex(base_run_id, storage=storage).compare_runs(new_run_id, filters, limit=limit, cursor=cursor)


def suggest_instrumentation(run_id, event_id, question, *, storage):
    return RunIndex(run_id, storage=storage).suggest_instrumentation(event_id, question)
