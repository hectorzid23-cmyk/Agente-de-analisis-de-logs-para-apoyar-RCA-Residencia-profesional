"""Consultas de relaciones sobre una instantánea local de simulación."""
import hashlib
import json
import re
from copy import deepcopy
from functools import cached_property

from semana_3.consultas import CURSOR, PAGE_LIMIT, SCHEMA_VERSION, make_filter, warning
from semana_4.consultas import READ_ERRORS, RunIndex as QueryIndex
from semana_5.agrupacion import related_groups
from semana_5.correlacion import correlate, event_epochs

CORRELATION = "correlate_monitor_scoreboard"
GROUPING = "group_related_events"
INCOMPLETE = {"decode_error", "decode_replacement", "known_truncated", "empty_content",
              "test_name_conflict", "seed_conflict"}


class RunIndex(QueryIndex):
    """Reutiliza una captura para consultas factuales y de relaciones."""

    @cached_property
    def _event_order(self):
        return {event["event_id"]: index for index, event in enumerate(self.events)}

    @cached_property
    def _epochs(self):
        return event_epochs(self.events)

    @cached_property
    def _transport(self):
        intact = self.status == "ok" and not any(item["code"] in INCOMPLETE for item in self.warnings)
        return correlate(self.events, intact, self._event_order, self._epochs)

    def correlate_monitor_scoreboard(self, filters=None, *, limit=20, cursor=None):
        return self._relations(CORRELATION, filters, limit, cursor)

    def group_related_events(self, filters=None, *, limit=20, cursor=None):
        return self._relations(GROUPING, filters, limit, cursor)

    def _relations(self, operation, filters, limit, cursor):
        parameters = dict(limit=limit, cursor=cursor)
        try:
            filters, matches = make_filter(filters)
            if type(limit) is not int or not 1 <= limit <= PAGE_LIMIT:
                raise ValueError(f"limit debe ser un entero entre 1 y {PAGE_LIMIT}.")
            scope = json.dumps([SCHEMA_VERSION, operation, self.run_id, filters], sort_keys=True, ensure_ascii=True)
            fingerprint = hashlib.sha256(scope.encode("ascii")).hexdigest()
            offset = 0
            if cursor is not None:
                token = CURSOR.fullmatch(cursor) if isinstance(cursor, str) else None
                if not token or token[1] != fingerprint:
                    raise ValueError("Cursor inválido para esta corrida, operación y filtros.")
                offset = int(token[2])
        except (ValueError, re.error) as exc:
            return self._response(operation, None, error=exc)
        if self.functional_result is None:
            return self._response(operation, filters, **parameters)

        through = offset + limit
        transport, records = self._transport
        if operation == CORRELATION:
            selection = [record for record in records if any(matches(event)
                         for event in (*record.monitor, *record.scoreboard))]
            data = dict(transport, records=[record.data() for record in selection[offset:through]])
        else:
            try:
                groups, unrelated = related_groups(self.events, self._signal_matches(None, None),
                                                    records, self._event_order, self._epochs, matches)
            except READ_ERRORS:
                response = self._response(operation, filters, **parameters)
                response["status"] = "partial"
                response["warnings"].append(warning("unreadable_capture",
                                                     "No se pudieron leer los registros físicos de la captura."))
                return response
            selection = groups
            data = dict(groups=[group.data(anchors) for group, anchors in groups[offset:through]],
                        unrelated=unrelated)
        total = len(selection)
        if offset and offset >= total:
            return self._response(operation, filters, error="Cursor fuera del resultado.", **parameters)
        data.update(total_matches=total, next_cursor=f"{fingerprint}.{through}" if through < total else None)
        return self._response(operation, filters, data=deepcopy(data), **parameters)


def correlate_monitor_scoreboard(run_id, filters=None, *, storage, limit=20, cursor=None):
    return RunIndex(run_id, storage=storage).correlate_monitor_scoreboard(filters, limit=limit, cursor=cursor)


def group_related_events(run_id, filters=None, *, storage, limit=20, cursor=None):
    return RunIndex(run_id, storage=storage).group_related_events(filters, limit=limit, cursor=cursor)
