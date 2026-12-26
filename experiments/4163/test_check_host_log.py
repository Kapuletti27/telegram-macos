"""Offline tests for the #4163 full app measurements."""
import copy
import json
import unittest

import check_host_log as host


def sample_log():
    client, loom = next(iter(host.PINS.items()))
    events = [dict(client=client, loom=loom, trace=False, commands_counted=False,
                   observations="output paths with changed mtime_ns or size")]
    rows = []
    summary = {}

    def add(name, n):
        events.append(dict(start=f"{n}-{name}"))
        edit = name in ("private", "public")
        count = int(name not in ("warm", "control"))
        output = dict(observed=4, changed=count, removed=0, objects=count,
                      executables=0, libraries=0, modules=0, products=[], by_target={})
        if name.endswith("private"):
            output.update(objects=0, executables=1, products=["Telegram.exe"])
        path = "D:/t/packages/TelegramHost/.build/out/debug/"
        path += "Telegram.exe" if name == "private" else "LoomCore.build/VoiceBlob.swift.obj"
        row = dict(case=name, cycle=n, seconds=float(n), jobs=4,
                   evidence=path if edit else "absent", stamp_count=2, changed_stamps=[],
                   app=output.copy(), helpers=output.copy())
        events.append(row)
        rows.append(row)
        if name != "warm":
            summary[name] = dict(n=3, low=1.0, median=2.0, high=3.0)

    add("warm", 1)
    for n in (1, 2, 3):
        add("control", n)
        for kind in (("public", "private") if n == 2 else ("private", "public")):
            add(kind, n)
            add("undo-" + kind, n)
    return events + [dict(summary=summary, restored=True)] + copy.deepcopy(rows)


class HostLogTests(unittest.TestCase):
    def test_log(self):
        lines = ["2026-12-26T10:00:00.1234567Z " + json.dumps(r) for r in sample_log()]
        result = host.check(host.records(["setup", *lines]))
        self.assertEqual(result["results"]["public"]["median"], 2.0)
        self.assertEqual(result["results"]["control"]["changed_paths"]["app"]["objects"], [0]*3)

    def test_cut_or_extra(self):
        data = sample_log()
        for n in range(len(data)):
            with self.assertRaises(ValueError):
                host.check(data[:n])
        with self.assertRaises(ValueError):
            host.check(data + [data[-1]])

    def test_bad_claims(self):
        for idx, update, msg in [
            (0, dict(loom="other"), "unknown client"),
            (1, dict(start="2-warm"), "expected"),
            (6, dict(jobs=2), "parallelism"),
            (6, dict(seconds=float("nan")), "time"),
            (6, dict(evidence="absent"), "marker path"),
            (6, dict(evidence="D:/t/packages/TelegramHost/.build/helpers-build/Telegram.exe"), "marker path"),
            (8, dict(evidence="Telegram.exe"), "survived"),
            (33, dict(restored=False), "restoration"),
            (33, dict(summary={}), "time summary"),
            (-1, dict(jobs=True), "cleanup copy"),
        ]:
            data = sample_log()
            data[idx].update(update)
            with self.subTest(idx=idx, msg=msg), self.assertRaisesRegex(ValueError, msg):
                host.check(data)

    def test_noisy_control_and_counts(self):
        for changes, msg in [(dict(objects=1, changed=1), "control recompiled"),
                             (dict(modules=1), "inconsistent"), (dict(objects=False), "count")]:
            data = sample_log()
            data[4]["helpers"].update(changes)
            with self.assertRaisesRegex(ValueError, msg):
                host.check(data)

    def test_consistent_but_invalid_echo(self):
        for idx, fields, msg in [
            (6, dict(stamp_count=-1), "fingerprints"),
            (6, dict(changed_stamps=True), "fingerprints"),
            (6, dict(changed_stamps=["a", "a"]), "fingerprints"),
            (6, dict(evidence="D:/t/packages/TelegramHost/.build/other/LoomCore/VoiceBlob.o"), "evidence"),
            (6, dict(app=sample_log()[10]["app"]), "evidence"),
            (8, dict(app=sample_log()[4]["app"]), "undo without output"),
            (4, dict(helpers=dict(sample_log()[4]["helpers"], observed=0)), "coverage"),
            (4, dict(app=dict(sample_log()[4]["app"], by_target=False)), "output detail"),
        ]:
            data = sample_log()
            data[idx].update(fields)
            data[33 + idx // 2].update(fields)
            with self.subTest(msg=msg), self.assertRaisesRegex(ValueError, msg):
                host.check(data)

    def test_error_after_results(self):
        with self.assertRaisesRegex(ValueError, "Actions error"):
            host.check(host.records([*map(json.dumps, sample_log()), "##[error]failure"]))


if __name__ == "__main__":
    unittest.main()
