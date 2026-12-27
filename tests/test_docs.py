"""The documents promise only what the program does."""
import re
import unittest
from pathlib import Path

from content_archive import __version__, cli, companions, readers, save

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/yichen-content-archive"
GUIDES = [SKILL / "SKILL.md", *sorted((SKILL / "references").glob("*.md"))]


def text(path):
    return path.read_text(encoding="utf-8")


class DocumentTests(unittest.TestCase):
    def test_standalone_install_keeps_license_and_notices(self):
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            with self.subTest(file=name):
                self.assertEqual((SKILL / name).read_bytes(), (ROOT / name).read_bytes())
        terms = text(SKILL / "LICENSE")
        self.assertIn("non-commercial personal", terms)
        self.assertIn("business-operational purpose", terms)
        self.assertIn("prior written permission", " ".join(terms.split()))
        notices = text(SKILL / "THIRD_PARTY_NOTICES.md")
        self.assertIn("Copyright (c) 2026 Yichen (@mcncarl)", notices)
        self.assertIn("MIT License", notices)
        for path in (ROOT / "README.md", ROOT / "README.en.md", SKILL / "SKILL.md"):
            with self.subTest(file=path.name):
                self.assertIn("](LICENSE)", text(path))

    def test_the_header_fits_every_client(self):
        header = text(SKILL / "SKILL.md").split("---\n")[1]
        fields = dict(line.split(": ", 1) for line in header.strip().splitlines())
        self.assertEqual((set(fields), fields["name"]), ({"name", "description"}, SKILL.name))
        self.assertLessEqual(len(fields["description"]), 1024)
        self.assertNotRegex(fields["description"], r"[<>]|: ")

    def test_every_platform_is_described_everywhere(self):
        places = {path.name: text(path) for path in (ROOT / "README.md", SKILL / "SKILL.md", SKILL / "references/platforms.md")}
        places["the drawing in README.md"] = places["README.md"].split("```mermaid")[1].split("```")[0]
        for place, words in places.items():
            for reader in readers.READERS.values():
                with self.subTest(place=place, platform=reader.NAME):
                    self.assertIn(reader.NAME, words)
        self.assertEqual(len(readers.READERS), 16)

    def test_both_front_pages_name_the_same_prices_and_the_maker(self):
        offers = [text(ROOT / name).split(heading)[1].split("\n## ")[0] for name, heading in (("README.md", "## 免费拿不到的"), ("README.en.md", "## Paid gaps"))]
        chinese, english = (sorted(float(price) for price in re.findall(r"\b0\.\d+", offer)) for offer in offers)
        self.assertGreater(len(chinese), 10)
        self.assertEqual(chinese, english)
        for words, maker in ((offers[0], "是逸尘做的付费服务"), (offers[1], "a paid service by Yichen"),
                             (text(SKILL / "SKILL.md"), "作者逸尘的付费服务"), (text(SKILL / "references/platforms.md"), "作者逸尘的付费服务")):
            self.assertIn(maker, words)

    def test_every_command_in_the_guides_is_accepted(self):
        commands = [line for path in (*GUIDES, ROOT / "README.md", ROOT / "README.en.md") for line in re.findall(r'^python3 \S*archive\.py"? (.+)$', text(path), re.M)]
        self.assertGreater(len(commands), 12)
        for line in commands:
            with self.subTest(command=line):
                words = [quoted or plain for quoted, plain in re.findall(r'"([^"]*)"|(\S+)', line)]
                cli.parser().parse_args(words)

    def test_every_option_is_explained_and_every_explained_option_exists(self):
        guide = text(SKILL / "references/library.md")
        actions = next(iter(cli.parser()._subparsers._group_actions)).choices["save"]._actions
        for option in {name for action in actions for name in action.option_strings if name.startswith("--")} - {"--help"}:
            self.assertIn(option, guide)
        known = {name for command in next(iter(cli.parser()._subparsers._group_actions)).choices.values() for action in command._actions for name in action.option_strings}
        for path in GUIDES:
            for option in set(re.findall(r"`(--[a-z-]+)", text(path))):
                with self.subTest(file=path.name, option=option):
                    self.assertIn(option, known)

    def test_every_status_and_reason_has_a_line(self):
        guide = text(SKILL / "references/library.md")
        source = "".join(text(path) for path in (SKILL / "scripts/content_archive").rglob("*.py"))
        raised = set(re.findall(r'SaveError\(\s*"([a-z_]+)"', source)) | set(re.findall(r'"((?:video|text|thread):[a-z_]+)"', source))
        self.assertGreater(len(raised), 30)
        for word in ("saved", "existing", "incomplete", "remaining", "unavailable", "failed", "unsupported", "repeated", "resting", "disk_low", "interrupted", "paid_run_interrupted",
                     "transcript:partial", "missing_dependency", "missing_credential", "transcription_failed", *save.REFUSALS, *save.FINAL, *save.OPEN, *raised - {"members_only"}):
            with self.subTest(word=word):
                self.assertIn(f"`{word}`", guide)

    def test_links_between_the_files_work(self):
        for path in (ROOT / "README.md", ROOT / "README.en.md", *GUIDES):
            for target in re.findall(r"\]\((?!https?://)([^)#]+)", text(path)):
                with self.subTest(file=path.name, target=target):
                    self.assertTrue((path.parent / target).exists())

    def test_versions_and_install_lines_agree(self):
        self.assertIn(f"## {__version__}\n", text(ROOT / "CHANGELOG.md"))
        self.assertIn("yichen-skills --skill yichen-asr", companions.ASR_INSTALL)
        for path in (ROOT / "README.md", ROOT / "README.en.md"):
            self.assertIn("npx skills add mcncarl/yichen-content-archive", text(path))


if __name__ == "__main__":
    unittest.main()
