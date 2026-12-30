"""Read feed files record by record, so one damaged record cannot stop the rest."""
import csv
import io
import json
import re

from src.validation import Result


def unreadable(source, text, reason):
    """Keep the original text of something that never became a record."""
    return Result(source, None, json.dumps(text), reason=reason)


def read_text(path):
    # utf-8-sig drops the marker Excel adds. Undecodable bytes survive as
    # surrogates, which validate() rejects for the affected record only.
    return path.read_bytes().decode("utf-8-sig", errors="surrogateescape")


def read_csv(source, text):
    lines = list(io.StringIO(text, newline=""))

    def parse(start):
        reader = csv.reader((lines[i] for i in range(start, len(lines))), strict=True)
        return next(reader), start + reader.line_num

    try:
        fields, position = parse(0)
        "".join(fields).encode("utf-8")
    except (StopIteration, csv.Error, UnicodeEncodeError):
        raise ValueError(f"{source}: unreadable CSV header") from None
    if not fields or not all(fields) or len(set(fields)) != len(fields):
        raise ValueError(f"{source}: missing or duplicate CSV headers")

    while position < len(lines):
        problem = None
        try:
            row, after = parse(position)
            # An unclosed quote can swallow later lines until the next quote.
            if after > position + 1 and len(row) != len(fields):
                problem = "unclosed quote"
        except csv.Error as error:
            problem = str(error)
        if problem:
            # Reject this line alone and try again from the next one.
            yield unreadable(source, lines[position].rstrip("\r\n"),
                             f"line {position + 1}: unreadable CSV ({problem})")
            position += 1
            continue
        position = after
        if not row:
            continue
        record = dict(zip(fields, row))
        if len(row) > len(fields):
            record[None] = row[len(fields):]
        for field in fields[len(row):]:
            record[field] = None
        yield record


def read_json(source, text):
    try:
        records = json.loads(text)
    except (ValueError, RecursionError):
        yield from recover_json(source, text)
        return
    if not isinstance(records, list):
        raise ValueError(f"{source}: expected a JSON array")
    yield from records


def recover_json(source, text):
    """Keep every complete object in a damaged array and reject the text between them."""
    opening = re.match(r"\s*\[", text)
    if not opening:
        raise ValueError(f"{source}: expected a JSON array")
    decoder, position = json.JSONDecoder(), opening.end()
    while True:
        position = re.compile(r"[\s,]*").match(text, position).end()
        if position == len(text):
            yield unreadable(source, "", "file: JSON array is not closed, later records may be missing")
            return
        if text[position] == "]" and not text[position + 1:].strip():
            return
        try:
            record, position = decoder.raw_decode(text, position)
            yield record
        except (ValueError, RecursionError) as error:
            line = text.count("\n", 0, position) + 1
            following = re.compile(r"\}\s*,\s*(?=\{)").search(text, position)
            end = following.end() if following else len(text)
            detail = getattr(error, "msg", "invalid value")
            yield unreadable(source, text[position:end].strip(), f"line {line}: unreadable JSON ({detail})")
            position = end
            if not following:
                return


def read_feed(source, path):
    reader = read_json if path.suffix == ".json" else read_csv
    return reader(source, read_text(path))
