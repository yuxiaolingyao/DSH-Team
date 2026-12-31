"""Deterministic red-black tree workload. No generated code executed."""
import json
import random
import unittest
import test_serial_pool as harness


def red(node):
    return bool(node and node[1])


def rotate(node, side):
    child = node[side]
    other = 5 - side
    node[side], child[other] = child[other], node
    child[1], node[1] = node[1], True
    return child


def insert(node, value):
    if not node:
        return [value, True, None, None]
    if value != node[0]:
        side = 2 if value < node[0] else 3
        node[side] = insert(node[side], value)
    if red(node[3]) and not red(node[2]):
        node = rotate(node, 3)
    if red(node[2]) and red(node[2][2]):
        node = rotate(node, 2)
    if red(node[2]) and red(node[3]):
        node[1], node[2][1], node[3][1] = True, False, False
    return node


def verify(node, low, high, parent_red, found):
    if not node:
        return 1
    value, color, left, right = node
    if not low < value < high or (parent_red and color):
        raise ValueError("Order or red edge violation")
    found.add(value)
    left_height = verify(left, low, value, color, found)
    if left_height != verify(right, value, high, color, found):
        raise ValueError("Black height mismatch")
    return left_height + int(not color)


class TreeFlow(unittest.TestCase):
    setUp = harness.SerialTests.setUp
    run_jobs = harness.SerialTests.run_jobs

    def test_fault_repair(self):
        values = random.Random(1214).choices(range(500), k=1000)
        def execute(name, folder, prompt):
            target = folder / "tree.json"
            if name == "build":
                tree = None
                for value in values:
                    tree = insert(tree, value)
                    tree[1] = False
                if self.calls.count("build") == 1:
                    tree[1] = True
                target.write_text(json.dumps(tree))
                return "Tree delivered"
            tree = json.loads(target.read_text())
            if tree[1]:
                return "FAIL root is red"
            found = set()
            verify(tree, -1, 500, False, found)
            self.assertEqual(found, set(values))
            return "PASS"
        tasks = [harness.task("build","build",outputs=["tree.json"]),
                 harness.task("inspect","review",needs=["build"],repair="build")]
        batch = self.run_jobs(tasks, execute)
        self.assertEqual(self.calls,["build","inspect"]*2, batch["jobs"])
        self.assertEqual(batch["state"],"review", batch["jobs"])
        self.assertEqual(batch["jobs"]["inspect"]["summary"],"PASS")


if __name__ == "__main__":
    unittest.main()
