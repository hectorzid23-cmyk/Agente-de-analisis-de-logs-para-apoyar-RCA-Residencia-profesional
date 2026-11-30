"""Consultas factuales sobre una instantánea local de ingest_log."""
import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

from semana_3.parser import NUMBER, SEVERITIES, UNITS, parse_file, time_key
from semana_3.politica import decide, reconcile

SCHEMA_VERSION = "1.0"
RUN_ID = re.compile(r"R-[a-f0-9]{32}")
CURSOR = re.compile(r"([a-f0-9]{64})\.([1-9][0-9]{0,17})")
FILTERS = {"severity", "type", "test_name", "file_id", "message_id", "text", "regex",
           "time_from", "time_to", "time_unit"}
REGEX_ATOM = r"(?:\\[dDsSwW.^$*+?\\]|[^()[\]{}|^$*+?\\])"
REGEX_SUBSET = re.compile(rf"\^?(?:{REGEX_ATOM})*(?:{REGEX_ATOM}[*+?](?:{REGEX_ATOM})*)?\$?")
PAGE_LIMIT = 100
MESSAGE_LIMIT = 2000
DETAIL_LIMIT = 10


def make_filter(filters):
    filters = {} if filters is None else filters
    if not isinstance(filters, dict) or set(filters) - FILTERS:
        raise ValueError("Filtros desconocidos o formato inválido.")
    filters = dict(filters)
    for key, value in filters.items():
        if key in ("time_from", "time_to"):
            if type(value) not in (int, float, str) or not re.fullmatch(NUMBER, str(value)):
                raise ValueError("El tiempo debe ser un decimal no negativo en notación fija.")
            filters[key] = str(value)
        elif key == "message_id" and value == "":
            continue
        elif not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise ValueError("Cada filtro de texto admite de 1 a 128 caracteres.")
    if filters.get("severity") not in (None, *SEVERITIES):
        raise ValueError("Severidad UVM no reconocida.")
    bounds = {"time_from", "time_to"} & filters.keys()
    unit = filters.get("time_unit")
    if bool(bounds) != (unit is not None) or unit not in (None, "raw", *UNITS):
        raise ValueError("Un intervalo requiere time_unit raw, fs, ps, ns, us, ms o s.")
    time_unit = None if unit == "raw" else unit
    lower, upper = (time_key(filters[key], time_unit) if key in filters else None
                    for key in ("time_from", "time_to"))
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("time_from debe ser menor o igual que time_to.")
    pattern = None
    if "regex" in filters:
        if len(filters["regex"]) > 80 or not REGEX_SUBSET.fullmatch(filters["regex"]):
            raise ValueError("Regex admite literales, puntos, clases escapadas, anclas y un solo cuantificador.")
        pattern = re.compile(filters["regex"], re.IGNORECASE)
    exact = {key: filters[key] for key in ("severity", "test_name", "file_id", "message_id") if key in filters}
    phrase = filters.get("text", "").casefold()

    def matches(event):
        if any(event[key] != value for key, value in exact.items()):
            return False
        if "type" in filters and filters["type"] not in event["types"]:
            return False
        if bounds:
            timestamp = event["time"]
            if timestamp is None or (timestamp["unit"] is None) != (unit == "raw"):
                return False
            value = time_key(timestamp["value"], timestamp["unit"])
            if (lower is not None and value < lower) or (upper is not None and value > upper):
                return False
        subject = event["message"][:MESSAGE_LIMIT]
        return (not phrase or phrase in subject.casefold()) and (pattern is None or pattern.search(subject))

    return filters, matches


def bounded_event(event):
    """Los campos extensos conservan su referencia a la captura completa."""
    result = deepcopy(event)
    message = result["message"]
    result["message_truncated"] = len(message) > MESSAGE_LIMIT
    result["message"] = message[:MESSAGE_LIMIT]
    return result


def warning(code, message, **details):
    return dict(code=code, message=message, **details)


class RunIndex:
    """Índice en memoria que se puede reutilizar para consultas sucesivas."""

    def __init__(self, run_id, *, storage):
        valid = isinstance(run_id, str) and RUN_ID.fullmatch(run_id)
        self.run_id = run_id if valid else None
        self.test_name = None
        self.status = "ok"
        self.warnings = []
        self.provenance = []
        self.events = []
        self.reports = []
        self.functional_result = None
        if not valid:
            self.status = "invalid_input"
            self.warnings.append(warning("invalid_run_id", "Identificador de corrida inválido."))
            return
        root = Path(storage).resolve()
        capture = root / run_id
        try:
            if capture.resolve().parent != root:
                raise ValueError("La ruta de la captura sale del almacenamiento configurado.")
            with self._member(capture, "manifest.json").open(encoding="utf-8") as src:
                manifest = json.load(src)
            if manifest["run_id"] != run_id or manifest["status"] not in ("ok", "partial"):
                raise ValueError("El manifiesto no corresponde a la corrida solicitada.")
            self._index(capture, manifest)
        except FileNotFoundError:
            self.status = "not_found" if not capture.exists() else "partial"
            self.warnings.append(warning("capture_unavailable", "Falta la captura o uno de sus registros."))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            self.status = "partial"
            self.functional_result = None
            self.warnings.append(warning("unreadable_capture", "No se pudo leer el manifiesto o sus registros."))

    @staticmethod
    def _member(capture, name):
        member = (capture / name).resolve()
        if member.parent != capture.resolve() or member.name != name:
            raise ValueError("Archivo ajeno a la captura.")
        return member

    def _index(self, capture, manifest):
        files, events, seeds, reports = [], [], [], []
        test_name = manifest["test_name"]
        for prov in manifest["provenance"]:
            records = prov["records"]
            if not records:
                files.append(dict(tool_totals=[], unscoped=[], reports=[]))
                continue
            if not re.fullmatch(r"F[0-9]{4,}\.jsonl", records) or records != prov["file_id"] + ".jsonl":
                raise ValueError("Nombre de registro físico inválido.")
            with self._member(capture, records).open(encoding="utf-8") as src:
                parsed = parse_file(src, test_name, expected_lines=prov["line_count"],
                                    expected_id=f'{self.run_id}:{prov["file_id"]}', log_file=prov["log_file"])
            parsed["reports"] = reconcile(parsed)
            seeds.extend(parsed["seeds"])
            events.extend(parsed["events"])
            reports.extend(parsed["reports"])
            files.append(parsed)

        self.test_name = test_name
        self.status = manifest["status"]
        self.provenance = manifest["provenance"]
        self.events = events
        self.reports = reports
        capture_warnings = manifest["warnings"]
        self.functional_result = decide(events, files, capture_warnings)
        for code, count in Counter(item["code"] for item in capture_warnings).items():
            samples = [item for item in capture_warnings if item["code"] == code][:DETAIL_LIMIT]
            self.warnings.append(warning(code, samples[0]["message"], count=count, samples=samples))
        values = {seed["value"] for seed in seeds}
        if len(values) == 1:
            seed = next(iter(values))
            for event in events:
                event["seed"] = seed
        elif values:
            self.warnings.append(warning("seed_conflict", "Se encontraron semillas distintas.",
                                         count=len(seeds), samples=seeds[:DETAIL_LIMIT]))
            if self.functional_result["result"] == "PASS":
                self.functional_result = dict(result="INDETERMINADO", reason_code="seed_conflict",
                                              evidence_count=len(seeds), evidence=seeds[:5])
        if distinct := Counter(report["status"] for report in reports if report["status"] != "matched"):
            self.warnings.append(warning("uvm_summary_comparison", "El agregado muestra diferencias o alcance ambiguo.",
                                         counts=dict(distinct)))
        unscoped = [row for parsed in files for row in parsed["unscoped"]]
        if unscoped:
            self.warnings.append(warning("unscoped_uvm_counts", "Se omitieron filas de conteo sin encabezado de resumen.",
                                         count=len(unscoped), samples=unscoped[:DETAIL_LIMIT]))
        if missing_unit := sum(parsed.get("timed_without_unit", 0) for parsed in files):
            self.warnings.append(warning("time_unit_unreported", "Usar time_unit raw para tiempos sin unidad explícita.",
                                         count=missing_unit))

    def _response(self, operation, filters, *, data=None, error=None, **parameters):
        status = "invalid_input" if error is not None else self.status
        warnings = self.warnings + ([warning("invalid_query", str(error))] if error is not None else [])
        return dict(schema_version=SCHEMA_VERSION, run_id=self.run_id, test_name=self.test_name, status=status,
                    query=dict(operation=operation, filters=filters, **parameters), data=data,
                    warnings=deepcopy(warnings), provenance=deepcopy(self.provenance))

    def count_events(self, filters=None):
        operation = "count_events"
        try:
            filters, matches = make_filter(filters)
        except (ValueError, re.error) as exc:
            return self._response(operation, None, error=exc)
        if self.functional_result is None:
            return self._response(operation, filters)
        selected = [event for event in self.events if matches(event)]
        severities = Counter(event["severity"] for event in selected)
        tests = Counter(event["test_name"] for event in selected)
        summary_status = Counter(report["status"] for report in self.reports)
        data = dict(total_matches=len(selected),
                    by_severity={severity: severities[severity] for severity in SEVERITIES},
                    without_uvm_severity=severities[None],
                    by_type=dict(Counter(tag for event in selected for tag in event["types"])),
                    by_test=[dict(test_name=name, count=count) for name, count in tests.items()],
                    uvm_summary=dict(scope="full_run_unfiltered", total=len(self.reports),
                                     comparison_counts=dict(summary_status), reports=self.reports[:DETAIL_LIMIT]),
                    functional_result=self.functional_result)
        return self._response(operation, filters, data=deepcopy(data))

    def search_events(self, filters=None, limit=20, cursor=None):
        operation = "search_events"
        try:
            filters, matches = make_filter(filters)
            if type(limit) is not int or not 1 <= limit <= PAGE_LIMIT:
                raise ValueError("limit debe ser un entero entre 1 y 100.")
            scope = json.dumps([SCHEMA_VERSION, self.run_id, filters], sort_keys=True, ensure_ascii=True)
            fingerprint = hashlib.sha256(scope.encode("ascii")).hexdigest()
            offset = 0
            if cursor is not None:
                token = CURSOR.fullmatch(cursor) if isinstance(cursor, str) else None
                if not token or token[1] != fingerprint:
                    raise ValueError("Cursor inválido para esta corrida y estos filtros.")
                offset = int(token[2])
        except (ValueError, re.error) as exc:
            return self._response(operation, None, error=exc)
        if self.functional_result is None:
            return self._response(operation, filters, limit=limit, cursor=cursor)

        selected = [event for event in self.events if matches(event)]
        if offset and offset >= len(selected):
            return self._response(operation, filters, error="Cursor fuera del resultado.")
        end = offset + limit
        next_cursor = f"{fingerprint}.{end}" if end < len(selected) else None
        data = dict(total_matches=len(selected), events=[bounded_event(event) for event in selected[offset:end]],
                    next_cursor=next_cursor)
        return self._response(operation, filters, limit=limit, cursor=cursor, data=data)


def count_events(run_id, filters=None, *, storage):
    return RunIndex(run_id, storage=storage).count_events(filters)


def search_events(run_id, filters=None, limit=20, cursor=None, *, storage):
    return RunIndex(run_id, storage=storage).search_events(filters, limit, cursor)
