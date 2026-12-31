"""Distribution and invocation contracts. No claim about a host model's routing."""
from pathlib import Path
import re
import unittest

import yaml

from maintainer.build_skill import ROOT, RUNTIME


def read(filename):
    return (ROOT / filename).read_text(encoding="utf-8")


class AddEntry(unittest.TestCase):
    def test_workbuddy_command_stays_manual(self):
        command = "integrations/workbuddy/commands/add.md"
        self.assertIn(command, RUNTIME)
        header, options, body = read(command).split("---", 2)
        self.assertEqual(header, "")
        self.assertEqual(set(yaml.safe_load(options)), {"description", "argument-hint"})
        self.assertIn("ai-data-delivery", body)
        self.assertNotIn("!`", body)
        self.assertNotIn("$ARGUMENTS", body)
        self.assertFalse(any(".workbuddy" in Path(x).parts or ".codebuddy" in Path(x).parts
                             for x in RUNTIME))

    def test_shortcuts_visible_before_full_skill_load(self):
        for lang in ("", ".zh-CN"):
            entry = f"SKILL{lang}.md"
            _, header, instructions = read(entry).split("---", 2)
            info = yaml.safe_load(header)
            self.assertEqual(info["name"], "ai-data-delivery")
            self.assertEqual(info["allowed-tools"], "Read")
            for trigger in ("add", "/add", "ADD", "add 打开工作台", "add 试用样例"):
                self.assertIn(trigger, info["description"])
            self.assertIn("git add", instructions)
            guide = f"references/advanced{lang}.md"
            self.assertIn(guide, instructions)
            for path in [entry, guide, f"README{lang}.md"]:
                for href in re.findall(r"\]\(([^)#]+)", read(path)):
                    if "://" not in href:
                        resolved = (ROOT / path).parent.joinpath(href).resolve()
                        self.assertIn(resolved.relative_to(ROOT).as_posix(), RUNTIME, path)
