"""Correspondencia determinista de eventos observados en dos capturas."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations

from semana_3.consultas import DETAIL_LIMIT
from semana_3.parser import HEADER, LOG_TIME, NATIVE_SOURCE, SEED, content, transaction_fields
from semana_4.resumen import METADATA_TEXT_LIMIT, describe_result
from semana_5.correlacion import IDENTITY, MONITOR, SCOREBOARD, _key, event_reference, printed_values

STATUSES = ("persistent", "changed", "new", "disappeared", "ambiguous")
MATCHING_RULES = {
    "same_event": "Dentro de la misma captura se conserva el event_id.",
    "transaction": "Mismo perfil, rol, TID, canal y calificadores de transporte impresos.",
    "signal": "Mismas rutas de señal explícitas, ID de mensaje, emisor y calificadores impresos.",
    "uvm": "Mismo ID de mensaje, emisor y calificadores de transacción o byte impresos.",
    "source": "Diagnóstico del mismo tipo con ubicación fuente explícita compartida.",
    "literal": "Mismo texto normalizado del diagnóstico sin identidad estructurada.",
    "ambiguity": "Una identidad insuficiente o varias correspondencias posibles impiden elegir un par.",
    "changes": "Se comparan severidad, tipos, contenido y campos impresos. Se omiten posición física y tiempo de simulación.",
}
REASONS = {
    "persistent": "Se observó el mismo evento con contenido equivalente en ambas capturas.",
    "changed": "Hay un par identificable con diferencias en los datos registrados.",
    "new": "El evento solo se observó en la captura nueva.",
    "disappeared": "El evento solo se observó en la captura base.",
    "ambiguous": MATCHING_RULES["ambiguity"],
}


def evidence(run_id, event):
    item = dict(event_reference(event), run_id=run_id, types=list(event["types"]),
                message=event["message"][:METADATA_TEXT_LIMIT],
                message_truncated=len(event["message"]) > METADATA_TEXT_LIMIT)
    if "source_file" in event:
        item.update(source_file=event["source_file"][:METADATA_TEXT_LIMIT], source_line=event["source_line"])
    return item


def transport_summary(index):
    result, _ = index._transport
    return {name: result[name] for name in ("status", "reason_code", "reason", "counts")}


def _seed(index):
    if index.events:
        return index.events[0]["seed"]
    # Un log puede contener solo la orden de ejecución, sin eventos semánticos.
    seeds = set()
    for file in index.provenance:
        for row in index._rows(file):
            text = content(row["texto_original"])
            if not row.get("decoding_lossy") and not HEADER.match(text):
                seeds.update(match[1] for match in SEED.finditer(text))
    return next(iter(seeds)) if len(seeds) == 1 else None


def summarize(index, filters):
    result = index.count_events(filters)["data"]
    counts = {name: result[name] for name in ("total_matches", "by_severity", "by_type", "without_uvm_severity")}
    return dict(run_id=index.run_id, test_name=index.test_name, seed=_seed(index), status=index.status, counts=counts,
                functional_result=describe_result(result["functional_result"], index.warnings),
                correlation=transport_summary(index))


def count_deltas(base, new):
    result = {name: new[name] - base[name] for name in ("total_matches", "without_uvm_severity")}
    for name in ("by_severity", "by_type"):
        keys = sorted(base[name].keys() | new[name].keys())
        result[name] = {key: new[name].get(key, 0) - base[name].get(key, 0) for key in keys}
    return result


def _content(event):
    message = event["message"]
    # El parser conserva estos datos en el cuerpo de diagnósticos nativos y en campos separados.
    if "uvm_message" not in event["types"]:
        message = LOG_TIME.sub("", message)
        message = NATIVE_SOURCE.sub("", message)
    return " ".join(message.split())


def _identity(event, signals):
    if "transaction" in event:
        key, insufficient = _key(event, printed_values(event), 0)
        role = MONITOR if MONITOR in event["types"] else SCOREBOARD
        fields = tuple(key[name] for name in ("transaction_id", "channel", *IDENTITY))
        return ("transaction", key["profile"], role), fields, insufficient
    message_id, component = event["message_id"], event["component"]
    if signals or (message_id and component):
        values = transaction_fields(event["message"])
        dimensions = (
            values.get("transaction_id", values.get("tid")), values.get("channel"), values.get("interface"),
            values.get("direction"), values.get("occurrence"), values.get("segment", values.get("reset_segment")),
            values.get("beat_id", values.get("beat")), values.get("byte_id", values.get("byte")),
        )
        family = ("signal", tuple(sorted(signals)), message_id, component) if signals else ("uvm", message_id, component)
        return family, dimensions, False
    if "source_file" in event:
        kind = "assertion" if "assertion" in event["types"] else "diagnostic"
        return ("source", kind, event["source_file"], event["source_line"]), (), False
    return ("literal", message_id, component, _content(event)), (), False


def _differences(before, after):
    changes = []
    for key in ("severity", "types"):
        if before[key] != after[key]:
            changes.append((key, before[key], after[key]))
    left, right = _content(before), _content(after)
    if left != right:
        old_fields, new_fields = transaction_fields(left), transaction_fields(right)
        for key in sorted(old_fields.keys() | new_fields.keys()):
            if old_fields.get(key) != new_fields.get(key):
                changes.append((key, old_fields.get(key), new_fields.get(key)))
        changes.append(("message", left, right))
    return changes


def _difference(field, before, after):
    result = dict(field=field, before=before, after=after)
    for name, value in tuple(result.items()):
        if isinstance(value, str) and len(value) > METADATA_TEXT_LIMIT:
            result[name] = value[:METADATA_TEXT_LIMIT]
            result["truncated"] = True
    return result


@dataclass
class Comparison:
    status: str
    rule: str
    before: list
    after: list
    differences: list

    def data(self, base_id, new_id, matches):
        def sample(run_id, events):
            selected = events[:DETAIL_LIMIT]
            if len(events) > DETAIL_LIMIT and not any(matches(item) for item in selected):
                anchor = next((event for event in events[DETAIL_LIMIT:] if matches(event)), None)
                if anchor is not None:
                    selected[-1] = anchor
            return [evidence(run_id, item) for item in selected]

        return dict(status=self.status, reason_code=self.status, reason=REASONS[self.status], matching_rule=self.rule,
                    before=sample(base_id, self.before), after=sample(new_id, self.after),
                    before_total=len(self.before), after_total=len(self.after),
                    differences=[_difference(*item) for item in self.differences[:DETAIL_LIMIT]],
                    differences_total=len(self.differences))


def _compatible_groups(keys):
    """Agrupa alternativas compatibles cuando una captura omite parte de la identidad."""
    masks = defaultdict(list)
    for key in keys:
        masks[tuple(index for index, value in enumerate(key) if value is not None)].append(key)
    if len(masks) == 1:
        return [[key] for key in keys]
    representatives = {key: key for key in keys}

    def head(item):
        while representatives[item] != item:
            representatives[item] = representatives[representatives[item]]
            item = representatives[item]
        return item

    for left, right in combinations(masks, 2):
        common = sorted(set(left).intersection(right))
        candidates = defaultdict(list)
        for mask in (left, right):
            for key in masks[mask]:
                projection = tuple(key[index] for index in common)
                candidates[projection].append((mask, key))
        for options in candidates.values():
            if options[0][0] != options[-1][0]:
                representative = head(options[0][1])
                for _, key in options[1:]:
                    representatives[head(key)] = representative
    groups = defaultdict(list)
    for key in keys:
        groups[head(key)].append(key)
    return groups.values()


def _observations(index, same_run):
    signals = defaultdict(set)
    if not same_run:
        for ref in index._signal_matches(None, None):
            if ref["event_id"] is not None:
                signals[ref["event_id"]].add(ref["signal_path"])
    for event in index.events:
        event_id = event["event_id"]
        if same_run:
            yield ("same_event", event_id), (), False, event
        else:
            yield (*_identity(event, signals.get(event_id)), event)


def _compare_bucket(family, bucket, base, new):
    for alternatives in _compatible_groups(bucket):
        entries = [entry for key in alternatives for entry in bucket[key]]
        before = [event for side, _, event in entries if side == "base"]
        after = [event for side, _, event in entries if side == "new"]
        unknown = any(insufficient for _, insufficient, _ in entries)
        if unknown or (before and after and (len(before) > 1 or len(after) > 1 or len(alternatives) > 1)):
            before.sort(key=lambda event: base._event_order[event["event_id"]])
            after.sort(key=lambda event: new._event_order[event["event_id"]])
            yield Comparison("ambiguous", family[0], before, after, [])
        elif before and after:
            differences = _differences(before[0], after[0])
            yield Comparison("changed" if differences else "persistent", family[0], before, after, differences)
        elif before:
            for event in before:
                yield Comparison("disappeared", family[0], [event], [], [])
        else:
            for event in after:
                yield Comparison("new", family[0], [], [event], [])


def compare(base, new, matches, offset, limit):
    buckets = defaultdict(lambda: defaultdict(list))
    for side, index in (("base", base), ("new", new)):
        for family, dimensions, insufficient, event in _observations(index, base.run_id == new.run_id):
            buckets[family][dimensions].append((side, insufficient, event))
    records = []
    for family, bucket in buckets.items():
        for item in _compare_bucket(family, bucket, base, new):
            if any(matches(event) for event in item.before) or any(matches(event) for event in item.after):
                records.append(item)
    records.sort(key=lambda item: (0, base._event_order[item.before[0]["event_id"]]) if item.before else
                 (1, new._event_order[item.after[0]["event_id"]]))
    tally = Counter(item.status for item in records)
    return dict(counts={name: tally[name] for name in STATUSES}, total_matches=len(records),
                records=[item.data(base.run_id, new.run_id, matches) for item in records[offset:offset + limit]],
                matching_rules=dict(MATCHING_RULES))
