"""Identidad, comparación y cobertura del transporte monitor → scoreboard."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import combinations

from semana_3.consultas import DETAIL_LIMIT
from semana_3.parser import COLON_FIELD, FIELD, time_key
from semana_4.resumen import METADATA_TEXT_LIMIT, reference

MONITOR = "monitor_publish"
SCOREBOARD = "scoreboard_receive"
OUTCOMES = ("matched", "missing_at_scoreboard", "unexpected_at_scoreboard",
            "duplicate", "field_mismatch", "ambiguous")
IDENTITY = ("interface", "direction", "occurrence", "segment", "beat_id")
IDENTITY_ALIASES = {"beat_id": ("beat_id", "beat"), "segment": ("segment", "reset_segment")}
COVERAGE = ("file_id", "epoch", "profile", "channel", "interface", "direction", "segment")
CLOSURE_QUALIFIERS = ("channel", "interface", "direction", "segment")
BOUNDARIES = {"RESET", "RESET_ASSERTED", "RESET_DEASSERTED", "RESET_BEGIN", "RESET_END",
              "FLUSH", "FLUSH_BEGIN", "FLUSH_END"}
SYNTHETIC_FIELDS = {
    "data": ("data",), "address": ("address", "addr"), "strb": ("strb",), "resp": ("resp",),
    "size": ("size",), "length": ("length", "len"), "last": ("last",), "burst": ("burst",),
    "byte_enable": ("byte_enable", "byte_en"),
}
FPU_FIELDS = {
    "req": ("op", "op_a", "op_b", "imm", "fmt", "rm"),
    "rsp": ("result", "exception"),
}
RECORD_REASONS = {
    "paired_fields_equal": "Los campos relevantes impresos coinciden en ambos lados.",
    "confirmed_missing_at_scoreboard": "El tramo documentado cerró sin recepción para esta publicación.",
    "confirmed_unexpected_at_scoreboard": "El tramo documentado cerró sin publicación para esta recepción.",
    "duplicate_explicit_occurrence": "Un lado repite la misma identidad con ocurrencia explícita.",
    "printed_field_mismatch": "Hay campos comparables con valores literales distintos.",
    "missing_identity": "Falta un TID, canal o dimensión de identidad unívoca.",
    "overlapping_identity": "La omisión de dimensiones permite más de una identidad compatible.",
    "reused_identity": "El TID se repite y falta una ocurrencia unívoca para emparejarlo.",
    "receive_before_publish": "El orden registrado sitúa la recepción antes de la publicación.",
    "insufficient_fields": "Faltan campos exigidos o hay valores impresos contradictorios en un mismo evento.",
    "open_transport": "Falta cobertura de ambos lados y cierre explícito posterior para confirmar el registro huérfano.",
}


def event_reference(event):
    item = dict(reference(event), time=dict(event["time"]) if event["time"] is not None else None,
                severity=event["severity"])
    for key in ("component", "message_id"):
        value = event[key]
        item[key] = value[:METADATA_TEXT_LIMIT] if value is not None else None
    return item


def printed_values(event):
    values = defaultdict(set)
    for pattern in (FIELD, COLON_FIELD):
        for match in pattern.finditer(event["message"]):
            values[match[1].lower()].add(match[2])
    return values


def observed_value(values, *aliases):
    observed = set().union(*(values.get(name, ()) for name in aliases))
    if len(observed) > 1:
        return None, True
    return next(iter(observed), None), False


def _key(event, values, epoch):
    transaction = event["transaction"]
    profile = "fpu" if event["message_id"].startswith("FPU_") else "synthetic"
    tid, conflict = observed_value(values, "tid", "transaction_id")
    channel, channel_conflict = observed_value(values, "channel")
    channel = channel or transaction["channel"]
    key = dict(file_id=event["file_id"], epoch=epoch, test_name=event["test_name"], seed=event["seed"],
               profile=profile, transaction_id=tid, channel=channel)
    conflict |= channel_conflict or (profile == "fpu" and channel != event["message_id"][-3:].lower())
    for name in IDENTITY:
        key[name], current_conflict = observed_value(values, *IDENTITY_ALIASES.get(name, (name,)))
        conflict |= current_conflict
    if any(isinstance(key[name], str) and len(key[name]) > METADATA_TEXT_LIMIT
           for name in ("transaction_id", "channel", *IDENTITY)):
        conflict = True
        for name in ("transaction_id", "channel", *IDENTITY):
            value = key[name]
            if isinstance(value, str) and len(value) > METADATA_TEXT_LIMIT:
                key[name] = None
    return key, conflict or tid is None or channel is None


def ordered(monitor, scoreboard):
    if monitor["log_line_end"] >= scoreboard["log_line_start"]:
        return False
    first, second = monitor["time"], scoreboard["time"]
    if first is not None and second is not None and (first["unit"] is None) == (second["unit"] is None):
        return time_key(first["value"], first["unit"]) <= time_key(second["value"], second["unit"])
    return True


def _differences(left, right, key):
    if key["profile"] == "fpu":
        required = FPU_FIELDS[key["channel"]]
        compared = {name: (name,) for name in required}
    else:
        required = ("data",)
        compared = SYNTHETIC_FIELDS
    differences, incomplete = [], False
    for name, aliases in compared.items():
        sent, sent_conflict = observed_value(left, *aliases)
        received, received_conflict = observed_value(right, *aliases)
        if sent_conflict or received_conflict:
            incomplete = True
        elif sent is not None and received is not None:
            if sent != received:
                differences.append((name, sent, received))
        elif name in required or sent is not None or received is not None:
            incomplete = True
    return differences, incomplete


def display_differences(differences):
    details = []
    for name, sent, received in differences:
        item = dict(field=name, monitor=sent[:METADATA_TEXT_LIMIT], scoreboard=received[:METADATA_TEXT_LIMIT])
        if len(sent) > METADATA_TEXT_LIMIT or len(received) > METADATA_TEXT_LIMIT:
            item["truncated"] = True
        details.append(item)
    return details


@dataclass
class Record:
    status: str
    reason_code: str
    key: dict
    monitor: list
    scoreboard: list
    differences: list = field(default_factory=list)

    def data(self):
        sides = dict(monitor=self.monitor, scoreboard=self.scoreboard)
        return dict(status=self.status, reason_code=self.reason_code, reason=RECORD_REASONS[self.reason_code],
                    key=self.key, differences=display_differences(self.differences),
                    evidence_totals={name: len(events) for name, events in sides.items()},
                    **{name: [event_reference(event) for event in events[:DETAIL_LIMIT]]
                       for name, events in sides.items()})


@dataclass
class Transaction:
    event: dict
    values: dict
    key: dict
    role: str


def _unknown_partitions(identities):
    """Une claves distintas si sus campos observados dejan identidades solapadas."""
    masks = defaultdict(list)
    leaders = {identity: identity for identity in identities}
    for identity in identities:
        masks[tuple(value is not None for value in identity)].append(identity)

    def leader(identity):
        while leaders[identity] != identity:
            leaders[identity] = leaders[leaders[identity]]
            identity = leaders[identity]
        return identity

    for left, right in combinations(masks, 2):
        common = [index for index in range(len(IDENTITY)) if left[index] and right[index]]
        peers = defaultdict(list)
        for keys, side in ((masks[left], 0), (masks[right], 1)):
            for identity in keys:
                peers[tuple(identity[index] for index in common)].append((identity, side))
        for possible in peers.values():
            if possible[0][1] == possible[-1][1]:
                continue
            first = leader(possible[0][0])
            for identity, _ in possible[1:]:
                leaders[leader(identity)] = first
    partitions = defaultdict(list)
    for identity in identities:
        partitions[leader(identity)].append(identity)
    return partitions.values()


def _same_possible_identity(first, second):
    identities = ("profile", "channel", "transaction_id", *IDENTITY)
    return all(first[key] is None or second[key] is None or first[key] == second[key] for key in identities)


def _make_record(transactions, covered, order, uncertain, *, overlapping=False, insufficient=False):
    left = sorted((item for item in transactions if item.role == MONITOR),
                  key=lambda item: order[item.event["event_id"]])
    right = sorted((item for item in transactions if item.role == SCOREBOARD),
                   key=lambda item: order[item.event["event_id"]])
    monitor, scoreboard = [item.event for item in left], [item.event for item in right]
    key = dict(transactions[0].key)
    if overlapping:
        for name in IDENTITY:
            if len({item.key[name] for item in transactions}) > 1:
                key[name] = None
        return Record("ambiguous", "overlapping_identity", key, monitor, scoreboard)
    if insufficient:
        return Record("ambiguous", "missing_identity", key, monitor, scoreboard)
    if left and right and not ordered(monitor[0], scoreboard[0]):
        return Record("ambiguous", "receive_before_publish", key, monitor, scoreboard)
    if len(left) > 1 or len(right) > 1:
        status, code = ("duplicate", "duplicate_explicit_occurrence") if key["occurrence"] is not None else (
            "ambiguous", "reused_identity")
        return Record(status, code, key, monitor, scoreboard)
    if not left or not right:
        missing_role = SCOREBOARD if left else MONITOR
        unknown = uncertain.get((key["file_id"], key["epoch"], missing_role), ())
        if any(_same_possible_identity(key, item.key) for item in unknown):
            return Record("ambiguous", "overlapping_identity", key, monitor, scoreboard)
        location = tuple(key[name] for name in COVERAGE)
        if location not in covered:
            return Record("ambiguous", "open_transport", key, monitor, scoreboard)
        status = "missing_at_scoreboard" if left else "unexpected_at_scoreboard"
        return Record(status, "confirmed_" + status, key, monitor, scoreboard)
    differences, incomplete = _differences(left[0].values, right[0].values, key)
    if differences:
        return Record("field_mismatch", "printed_field_mismatch", key, monitor, scoreboard, differences)
    if incomplete:
        return Record("ambiguous", "insufficient_fields", key, monitor, scoreboard)
    return Record("matched", "paired_fields_equal", key, monitor, scoreboard)


def _capture_coverage(transactions, markers, intact):
    scopes = defaultdict(list)
    for item in transactions:
        key = item.key
        scopes[tuple(key[name] for name in COVERAGE)].append(item)
    covered = set()
    if intact:
        by_epoch = defaultdict(list)
        for event, epoch in markers:
            values = printed_values(event)
            observed = {name: observed_value(values, *IDENTITY_ALIASES.get(name, (name,)))
                        for name in CLOSURE_QUALIFIERS}
            if not any(conflict for _, conflict in observed.values()):
                by_epoch[(event["file_id"], epoch)].append((observed, event["log_line_start"]))
        for location, items in scopes.items():
            key = dict(zip(COVERAGE, location))
            last = items[-1].event["log_line_end"]
            sides = {item.role for item in items}
            if sides == {MONITOR, SCOREBOARD} and any(
                    line > last and all(value is None or key[name] == value for name, (value, _) in scope.items())
                    for scope, line in by_epoch[(key["file_id"], key["epoch"])]):
                covered.add(location)
    return covered, bool(scopes) and len(covered) == len(scopes)


def _global_status(counts, sides, closed, intact):
    if counts["field_mismatch"] or counts["duplicate"] or counts["unexpected_at_scoreboard"]:
        return "DIVERGENCE", "confirmed_divergence", "Se observaron alteraciones, duplicados o recepciones inesperadas."
    if counts["missing_at_scoreboard"]:
        return "LOSS", "confirmed_missing_at_scoreboard", "El tramo cerrado contiene publicaciones sin recepción."
    if closed and counts["matched"] and not counts["ambiguous"]:
        return "MATCH", "closed_transport_matched", "El tramo cerrado tiene pares completos con campos coincidentes."
    if not (sides[MONITOR] or sides[SCOREBOARD]):
        return "NOT_OBSERVABLE", "missing_both_sides", "Faltan publicaciones del monitor y recepciones del scoreboard."
    if not sides[MONITOR]:
        return "NOT_OBSERVABLE", "missing_monitor_publish", "Faltan publicaciones del monitor."
    if not sides[SCOREBOARD]:
        return "NOT_OBSERVABLE", "missing_scoreboard_receive", "Faltan recepciones del scoreboard."
    if not intact:
        return "NOT_OBSERVABLE", "incomplete_capture", "La captura no permite confirmar la integridad del tramo."
    if not closed:
        return "NOT_OBSERVABLE", "transport_not_closed", "Falta cobertura o cierre explícito posterior del transporte."
    return "NOT_OBSERVABLE", "ambiguous_transport", "Quedan identidades, órdenes o campos sin confirmar."


def event_epochs(events):
    epochs = Counter()
    by_event = {}
    for event in events:
        file_id = event["file_id"]
        if event["message_id"] in BOUNDARIES or "test_start" in event["types"]:
            epochs[file_id] += 1
        by_event[event["event_id"]] = epochs[file_id]
    return by_event


def correlate(events, intact, order, epochs):
    transactions, markers = [], []
    ambiguous = []
    uncertain = defaultdict(list)
    groups = defaultdict(lambda: defaultdict(list))
    for event in events:
        file_id = event["file_id"]
        epoch = epochs[event["event_id"]]
        if event["message_id"] == "TRANSPORT_CLOSED":
            markers.append((event, epoch))
        if "transaction" not in event:
            continue
        role = MONITOR if MONITOR in event["types"] else SCOREBOARD
        values = printed_values(event)
        key, insufficient = _key(event, values, epoch)
        item = Transaction(event, values, key, role)
        transactions.append(item)
        if insufficient:
            ambiguous.append(item)
            uncertain[(file_id, epoch, role)].append(item)
            continue
        base = tuple(key[name] for name in ("file_id", "epoch", "profile", "transaction_id", "channel"))
        identity = tuple(key[name] for name in IDENTITY)
        groups[base][identity].append(item)
    covered, closed = _capture_coverage(transactions, markers, intact)
    records = [_make_record([item], covered, order, uncertain, insufficient=True) for item in ambiguous]
    for identities in groups.values():
        for part in _unknown_partitions(identities):
            collected = [item for identity in part for item in identities[identity]]
            records.append(_make_record(collected, covered, order, uncertain, overlapping=len(part) > 1))
    records.sort(key=lambda record: min(order[event["event_id"]] for event in record.monitor + record.scoreboard))

    tally = Counter(record.status for record in records)
    counts = {name: tally[name] for name in OUTCOMES}
    roles = Counter(item.role for item in transactions)
    sides = {name: roles[name] for name in (MONITOR, SCOREBOARD)}
    status, code, reason = _global_status(counts, sides, closed, intact)
    return dict(status=status, reason_code=code, reason=reason, scope="full_run_unfiltered",
                counts=counts, side_counts=sides,
                closure=dict(confirmed=closed, total=len(markers),
                             evidence=[event_reference(event) for event, _ in markers[:DETAIL_LIMIT]])), records
