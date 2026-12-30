# Skills shared between harnesses through ~/.agents/skills (the Agent Skills standard): Claude Code and Vibe both list
# them, a link is followed to the folder it points to, and the stack page says which other harnesses load each one.
# Run: .venv/bin/python -m unittest discover -s tests
import importlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lucidia.analysis.profile import _shared_skills
from lucidia.capture.stack.base import skill_paths
cc_scan = importlib.import_module("lucidia.clients.claude_code.scan")  # the packages export a scan() of that name
vibe_scan = importlib.import_module("lucidia.clients.vibe.scan")


class SharedSkillsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # A repository of skills kept elsewhere, linked into ~/.agents/skills under another folder name.
        self.repo = self.tmp / "repo" / "skill-notion"
        self.repo.mkdir(parents=True)
        (self.repo / "SKILL.md").write_text("---\nname: skill-notion\ndescription: My Notion wiki.\n---\nbody\n")
        self.shared = self.tmp / "home" / ".agents" / "skills"
        self.shared.mkdir(parents=True)
        (self.shared / "_NOTION").symlink_to(self.repo)
        # The same name in ~/.claude/skills: a separate item, not overwritten.
        own = self.tmp / "home" / ".claude" / "skills" / "skill-notion"
        own.mkdir(parents=True)
        (own / "SKILL.md").write_text("---\nname: skill-notion\ndescription: An older copy.\n---\n")
        for patcher in (mock.patch.object(cc_scan, "SHARED_SKILLS", self.shared),
                        mock.patch.object(cc_scan, "CLAUDE_DIR", self.tmp / "home" / ".claude"),
                        mock.patch.object(vibe_scan, "HOME", self.tmp / "home")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_link_followed(self):
        self.assertEqual(skill_paths(self.shared / "_NOTION"), [str(self.shared / "_NOTION"), str(self.repo)])
        self.assertEqual(skill_paths(self.repo), [str(self.repo)])

    def test_claude_code_reads_the_shared_folder(self):
        items = [i for i in cc_scan._skills({}, [], []) if i.name == "skill-notion"]
        self.assertEqual(sorted(i.section for i in items), [".agents", "user"])
        self.assertEqual(len({i.key() for i in items}), 2)  # both kept by the merge
        shared = next(i for i in items if i.section == ".agents")
        self.assertEqual(shared.scope, ".agents ~/.agents/skills")
        self.assertEqual(shared.detail["aliases"], ["_NOTION"])
        self.assertIn(str(self.repo), shared.paths)

    def test_each_harness_says_who_else_loads_it(self):
        items = cc_scan._skills({}, [], []) + vibe_scan._skills(self.tmp / "home" / ".vibe", {})
        _shared_skills(items)
        cc = next(i for i in items if i.group == "claude_code" and i.section == ".agents")
        vibe = next(i for i in items if i.group == "vibe")
        own = next(i for i in items if i.group == "claude_code" and i.section == "user")
        self.assertEqual(cc.detail["also_loaded_by"], ["Mistral Vibe"])
        self.assertEqual(vibe.detail["also_loaded_by"], ["Claude Code"])
        self.assertNotIn("also_loaded_by", own.detail)  # another folder: not the same skill


if __name__ == "__main__":
    unittest.main()
