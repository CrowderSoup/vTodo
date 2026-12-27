#!/usr/bin/env python3
"""Generates deterministic Python reference cases for T02 (time zones, Fernet, PBKDF2, Django
signing and JSON). Test data only; writes one JSON file read by dev/prove.mjs."""
import argparse
import base64
import datetime as dt
import hashlib
import hmac
import json
import random
import struct
from pathlib import Path
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

rng = random.Random(20261226)
ZONES = ["America/Denver", "Europe/Berlin", "Asia/Tokyo", "Australia/Sydney", "Asia/Kolkata", "Pacific/Chatham", "America/Sao_Paulo", "Asia/Gaza"]
BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def b62(n):
    if n == 0:
        return "0"
    neg = n < 0
    n = abs(n)
    out = ""
    while n:
        n, r = divmod(n, 62)
        out = BASE62[r] + out
    return ("-" if neg else "") + out


def b64u(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def time_cases():
    wall_cases, wall_exp = [], []
    epoch_cases, epoch_exp = [], []
    offset_cases, offset_exp = [], []
    trans_count = 0
    for z in ZONES:
        zi = ZoneInfo(z)
        # random wall times and UTC epochs across 2020..2040
        for _ in range(120):
            y = rng.randint(2020, 2040)
            mo = rng.randint(1, 12)
            d = rng.randint(1, 28)
            h, mi, s = rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59)
            wall_cases.append([z, str(y), str(mo), str(d), str(h), str(mi), str(s)])
            local = dt.datetime(y, mo, d, h, mi, s, tzinfo=zi)
            wall_exp.append(str(int(local.timestamp())))
        for _ in range(80):
            epoch = rng.randint(int(dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc).timestamp()), int(dt.datetime(2040, 12, 31, 23, 59, 59, tzinfo=dt.timezone.utc).timestamp()))
            epoch_cases.append([z, str(epoch)])
            epoch_exp.append(dt.datetime.fromtimestamp(epoch, dt.timezone.utc).astimezone(zi).strftime("%Y-%m-%dT%H:%M:%S"))
            offset_cases.append([z, str(epoch)])
            offset_exp.append(str(int(dt.datetime.fromtimestamp(epoch, dt.timezone.utc).astimezone(zi).utcoffset().total_seconds())))
        # every offset transition in 2020..2040: wall times around both daylight-saving changes
        start = int(dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc).timestamp())
        end = int(dt.datetime(2041, 1, 1, tzinfo=dt.timezone.utc).timestamp())
        prev = dt.datetime.fromtimestamp(start, dt.timezone.utc).astimezone(zi).utcoffset()
        t = start + 3600
        transitions = []
        while t < end:
            cur = dt.datetime.fromtimestamp(t, dt.timezone.utc).astimezone(zi).utcoffset()
            if cur != prev:
                transitions.append(t)
                prev = cur
            t += 3600
        for tr in transitions:
            trans_count += 1
            local_after = dt.datetime.fromtimestamp(tr, dt.timezone.utc).astimezone(zi)
            local_before = dt.datetime.fromtimestamp(tr - 1, dt.timezone.utc).astimezone(zi)
            center = local_before.replace(minute=0, second=0, microsecond=0)
            for k in range(-8, 9):
                loc = center + dt.timedelta(minutes=15 * k)
                wall_cases.append([z, str(loc.year), str(loc.month), str(loc.day), str(loc.hour), str(loc.minute), str(loc.second)])
                # Python fold=0 reference; nonexistent times use the offset before the transition
                ref = dt.datetime(loc.year, loc.month, loc.day, loc.hour, loc.minute, loc.second, tzinfo=zi)
                wall_exp.append(str(int(ref.timestamp())))
    valid = ["UTC", "America/Denver", "Europe/Berlin", "Asia/Kolkata", "Pacific/Chatham", "US/Eastern", "Etc/UTC", "Not/AZone", "", "Mars/Olympus", "America/denver"]
    valid_case = [[z] for z in valid]
    valid_exp = []
    for z in valid:
        try:
            ZoneInfo(z)
            valid_exp.append("1")
        except Exception:
            valid_exp.append("0")
    return {
        "time_wall": {"cases": wall_cases, "expected": wall_exp},
        "time_epoch": {"cases": epoch_cases, "expected": epoch_exp},
        "time_offset": {"cases": offset_cases, "expected": offset_exp},
        "time_valid": {"cases": valid_case, "expected": valid_exp},
    }, trans_count


def fernet_token(key_b64, ts, iv, plain):
    key = base64.urlsafe_b64decode(key_b64 + "=" * (-len(key_b64) % 4))
    sign_key, enc_key = key[:16], key[16:]
    pad = 16 - (len(plain) % 16)
    padded = plain + bytes([pad]) * pad
    enc = Cipher(algorithms.AES(enc_key), modes.CBC(iv)).encryptor()
    ct = enc.update(padded) + enc.finalize()
    body = b"\x80" + struct.pack(">Q", ts) + iv + ct
    mac = hmac.new(sign_key, body, hashlib.sha256).digest()
    return b64u(body + mac)


def fernet_cases():
    keys = [b64u(bytes(rng.randrange(256) for _ in range(32))) for _ in range(6)]
    enc_cases, enc_exp = [], []
    dec_cases, dec_exp = [], []
    texts = ["", "a", "hello", "héllo ✨", "line1\nline2", "x" * 15, "x" * 16, "x" * 17, "y" * 31, "z" * 32, "日本語 🧪", "{\"n\":1.0,\"big\":9007199254740993}"]
    for i in range(2000):
        key = keys[i % len(keys)]
        ts = rng.randint(1577836800, 2524608000)
        iv = bytes(rng.randrange(256) for _ in range(16))
        text = rng.choice(texts) + ("" if i % 5 else str(i))
        token = fernet_token(key, ts, iv, text.encode("utf-8"))
        enc_cases.append([key, str(ts), iv.hex(), text])
        enc_exp.append(token)
        if i < 800:
            dec_cases.append([key, token])
            dec_exp.append(text)
    # bad tokens/keys
    for i in range(50):
        key = keys[i % len(keys)]
        other = keys[(i + 1) % len(keys)]
        token = fernet_token(key, 1700000000, bytes(16), b"secret")
        if i % 3 == 0:
            dec_cases.append([other, token])
        elif i % 3 == 1:
            dec_cases.append([key, token[:-2] + ("AA" if not token.endswith("AA") else "BB")])
        else:
            dec_cases.append([key, token[:20]])
        dec_exp.append("ERR")
    return {"fernet_encrypt": {"cases": enc_cases, "expected": enc_exp}, "fernet_decrypt": {"cases": dec_cases, "expected": dec_exp}}


def django_dump_text(obj):
    return json.dumps(obj, separators=(",", ":"))


def timestamp_sign_text(value, secret, salt, ts):
    payload = f"{value}:{b62(ts)}"
    key = hashlib.sha256((salt + "signer" + secret).encode()).digest()
    sig = b64u(hmac.new(key, payload.encode(), hashlib.sha256).digest())
    return f"{payload}:{sig}"


def sign_cases():
    secrets = ["ci-only-test-key-not-production", "s3cr3t-✨", "k" * 48]
    salts = ["waitlist-confirm", "django.core.signing", "salt ✨"]
    values = ["ada@example.com", "plain", "é✨", "", "a:b:c"]
    sign_cases_, sign_exp = [], []
    dumps_cases, dumps_exp, loads_cases, loads_exp = [], [], [], []
    for i in range(1000):
        sec, salt, val = rng.choice(secrets), rng.choice(salts), rng.choice(values) + (str(i) if i % 3 == 0 else "")
        ts = rng.randint(1577836800, 1790000000)
        signed = timestamp_sign_text(val, sec, salt, ts)
        if i < 500:
            sign_cases_.append([val, sec, salt, str(ts)])
            sign_exp.append(signed)
        obj = rng.choice([
            {"email": val, "n": rng.randint(-1000, 1000), "ok": bool(i % 2), "f": 1.5},
            [val, None, i, 0.25],
            {"unicode": "✨ 日本語", "nested": {"a": [1, 2, 3]}},
            "just a string",
        ])
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        django_text = django_dump_text(obj)
        b64 = b64u(django_text.encode("latin-1"))
        token = timestamp_sign_text(b64, sec, salt, ts)
        dumps_cases.append([text, sec, salt, str(ts)])
        dumps_exp.append(token)
        if i < 600:
            now = ts + rng.randint(0, 1000)
            loads_cases.append([token, sec, salt, str(now), "172800"])
            loads_exp.append(django_text)
    # unsign valid, expired, tampered
    unsign_cases, unsign_exp = [], []
    for i in range(400):
        sec, salt, val = rng.choice(secrets), rng.choice(salts), rng.choice(values)
        ts = 1700000000 + i * 60
        signed = timestamp_sign_text(val, sec, salt, ts)
        now = ts + (200 if i % 4 == 0 else 50)
        max_age = 100 if i % 4 == 0 else 172800
        got = signed
        if i % 5 == 0:
            got = signed[:-1] + ("A" if signed[-1] != "A" else "B")
        unsign_cases.append([got, sec, salt, str(now), str(max_age)])
        unsign_exp.append("ERR" if (i % 4 == 0 or i % 5 == 0) else val)
    return {
        "sign": {"cases": sign_cases_, "expected": sign_exp},
        "sign_dumps": {"cases": dumps_cases, "expected": dumps_exp},
        "sign_unsign": {"cases": unsign_cases, "expected": unsign_exp},
        "sign_loads": {"cases": loads_cases, "expected": loads_exp},
    }


def pbkdf2_cases():
    cases256, exp256, cases512, exp512 = [], [], [], []
    dh_case, dh_exp, dv_case, dv_exp = [], [], [], []
    words = ["password", "pässwörδ ✨", "a" * 80, "", "123456"]
    salts = ["salt", "sälz ✨", "abcdef0123456789", ""]
    for i in range(1000):
        pw, salt = rng.choice(words) + (str(i) if i % 4 == 0 else ""), rng.choice(salts) + (str(i % 7) if i % 3 == 0 else "")
        it = rng.choice([1, 1, 2, 3, 5, 10, 25, 50, 100, 250])
        dk = rng.choice([16, 20, 32, 48, 64])
        cases256.append([pw, salt, str(it), str(dk)])
        exp256.append(hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), it, dk).hex())
    for i in range(400):
        pw, salt = "pw" + str(i), "salt" + str(i)
        it = rng.choice([1, 2, 5, 10, 25, 100])
        dk = rng.choice([16, 32, 48, 64])
        cases512.append([pw, salt, str(it), str(dk)])
        exp512.append(hashlib.pbkdf2_hmac("sha512", pw.encode(), salt.encode(), it, dk).hex())
    for i in range(400):
        pw, salt = "pw✨" + str(i), "salt✨" + str(i)
        it = rng.choice([1, 2, 5, 10, 50, 100])
        raw = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), it, 32)
        encoded = f"pbkdf2_sha256${it}${salt}${base64.b64encode(raw).decode()}"
        dh_case.append([pw, salt, str(it)])
        dh_exp.append(encoded)
        if i < 150:
            dv_case.append([pw, encoded])
            dv_exp.append("1")
            dv_case.append([pw + "x", encoded])
            dv_exp.append("0")
    return {
        "pbkdf2_256": {"cases": cases256, "expected": exp256},
        "pbkdf2_512": {"cases": cases512, "expected": exp512},
        "django_hash": {"cases": dh_case, "expected": dh_exp},
        "django_verify": {"cases": dv_case, "expected": dv_exp},
    }


def random_json(depth=0):
    choices = ["null", "bool", "int", "float", "str", "list", "obj"] if depth < 3 else ["null", "bool", "int", "float", "str"]
    k = rng.choice(choices)
    if k == "null":
        return None
    if k == "bool":
        return rng.choice([True, False])
    if k == "int":
        return rng.choice([0, 1, -1, 42, 9007199254740993, -9007199254740995, 10**20 + 7])
    if k == "float":
        return rng.choice([0.0, 1.5, -0.25, 100.0, 1e-05, 1e20, 3.141592653589793])
    if k == "str":
        return rng.choice(["", "hello", "héllo ✨", "日本語", "a\"b\\c\n\t", "\u0000\u0001", "emoji 🧪🏠", "line\r\nsep"])
    if k == "list":
        return [random_json(depth + 1) for _ in range(rng.randint(0, 4))]
    keys = ["a", "b", "é", "✨key", "with space", "q\"k", "n"]
    rng.shuffle(keys)
    return {key: random_json(depth + 1) for key in keys[: rng.randint(0, 4)]}


def json_cases():
    canon_cases, canon_exp, django_cases, django_exp, valid_cases, valid_exp = [], [], [], [], [], []
    for i in range(1200):
        v = random_json()
        text = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        if i % 3 == 0:
            text = json.dumps(v, ensure_ascii=False, indent=1)
        canon_cases.append([text])
        canon_exp.append(json.dumps(v, ensure_ascii=False, separators=(",", ":")))
        django_cases.append([text])
        django_exp.append(json.dumps(v, ensure_ascii=True, separators=(",", ":")))
    invalid = ["", "{", "}", "[1,]", "{\"a\":1,}", "'x'", "01", "+1", "{\"a\" 1}", "\"unterminated", "[1 2]", "true false", "nul"]
    for i, s in enumerate(invalid * 8):
        valid_cases.append([s])
        valid_exp.append("0")
    for i in range(100):
        v = random_json()
        s = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        valid_cases.append([s])
        valid_exp.append("1")
    return {
        "json_canonical": {"cases": canon_cases, "expected": canon_exp},
        "json_django": {"cases": django_cases, "expected": django_exp},
        "json_valid": {"cases": valid_cases, "expected": valid_exp},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    time_data, trans = time_cases()
    data = {}
    data.update(time_data)
    data.update(fernet_cases())
    data.update(pbkdf2_cases())
    data.update(sign_cases())
    data.update(json_cases())
    Path(args.out).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    counts = {k: len(v["cases"]) for k, v in data.items()}
    print(f"T02 cases: {sum(counts.values())} total, {len(time_data['time_wall']['cases'])} time wall cases across {trans} transitions; " + ", ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
