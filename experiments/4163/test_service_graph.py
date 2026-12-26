"""Regression tests for the #4163 SwiftPM dependency check."""
import unittest

import service_graph as g


def target(name, *edges):
    return {"name": name, "dependencies": list(edges)}


def local(name):
    return {"byName": [name, None]}


def product(name, package, platforms=None):
    return {"product": [name, package, None, {"platformNames": platforms} if platforms else None]}


def package(targets, products=(), dependencies=()):
    return dict(targets=targets, products=[dict(name=t["name"], targets=[t["name"]]) for t in products],
                dependencies=[{"fileSystem": [{"path": "../" + name}]} for name in dependencies])


def graph(head):
    loom = [target("LoomAssetCore", local("LoomAssetWire")), target("LoomAssetWire"),
            target("LoomCore"), target("LoomAssetClient", local("LoomCore"))]
    server = target("LoomAssetHelperServer",
                    local("LoomAssetContract" if head else "LoomAssetHelper"),
                    product("IsolatedXPC", "PlatformMac", ["macos"]),
                    product("IsolatedProcess", "PlatformIsolation", ["linux", "windows"]),
                    product("LoomAssetCore", "Loom"))
    targets = [target(g.ASSET, local("LoomAssetHelperServer")), server,
               target("LoomAssetHelper", product("LoomAssetClient", "Loom"), local("PlatformServices")),
               target(g.COMPILER, product("LoomCore", "Loom"))]
    if head:
        targets.append(target("LoomAssetContract", local("PlatformServices")))
    service = target("PlatformServices")
    isolated = target("IsolatedProcess")
    return {g.PACKAGE: package(targets, dependencies=["PlatformServices"]),
            "Loom": package(loom, loom),
            "PlatformServices": package([service], [service]),
            "PlatformIsolation": package([isolated], [isolated])}


class GraphTests(unittest.TestCase):
    def test_windows_graph_counts_unique_targets_and_shared_work(self):
        info = g.compare(graph(False), graph(True))
        self.assertEqual(info["asset_before"] - info["asset_after"], 2)
        self.assertEqual(info["pair_before"] - info["pair_after"], 1)
        self.assertEqual(info["added"], [g.PACKAGE + "/LoomAssetContract"])

    def test_reject_another_indirect_path_to_core(self):
        candidate = graph(True)
        candidate["Loom"]["targets"][1]["dependencies"].append(local("LoomCore"))
        with self.assertRaisesRegex(ValueError, "indirect route"):
            g.compare(graph(False), candidate)

    def test_reject_changes_to_compiler(self):
        candidate = graph(True)
        candidate[g.PACKAGE]["targets"][3]["dependencies"].append(local("LoomAssetContract"))
        with self.assertRaisesRegex(ValueError, "compiler"):
            g.compare(graph(False), candidate)

    def test_unknown_or_ambiguous_by_name_dependency_is_an_error(self):
        candidate = graph(True)
        candidate[g.PACKAGE]["dependencies"].clear()
        with self.assertRaisesRegex(ValueError, "Unresolved product"):
            g.closure(candidate, g.ASSET)
        candidate = graph(True)
        candidate[g.PACKAGE]["dependencies"].append({"fileSystem": [{"path": "../Extra"}]})
        candidate["Extra"] = candidate["PlatformServices"]
        with self.assertRaisesRegex(ValueError, "Unresolved product"):
            g.closure(candidate, g.ASSET)
