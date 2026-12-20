import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

MODULE_PATH = Path(__file__).resolve().parents[1] / "aws" / "package_frontend.py"
SPEC = importlib.util.spec_from_file_location("package_frontend", MODULE_PATH)
PACKAGER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PACKAGER)


class FrontendPackageTests(unittest.TestCase):
    def make_site(self, root: Path) -> None:
        for name in PACKAGER.PUBLIC_FILES:
            path = root.joinpath(*Path(name).parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            content = "window.PURSUIT_AUTH_CONFIG = {};" if name == "auth-config.js" else "asset"
            if name == "judge-evidence.json":
                content = json.dumps({"recording_type":"REAL_ENGINE_SYNTHETIC_EXECUTION", "execution_mode":"LOCAL_SYNTHETIC", "steps":[{}], "comparison":{"whole":{},"commitment":{},"participant":{}}})
            if name == "index.html":
                content = '<link rel="stylesheet" href="/css/public.css"><a href="/recorded-demo.html">Demo</a><a href="/coordinator.html">Coordinator</a><a href="/participant.html">Participant</a><script src="/js/judge-state.js"></script><script src="/js/http.js"></script><script src="/js/home.js"></script>'
            if name == "coordinator.html":
                content = '<link rel="stylesheet" href="/css/style.css"><link rel="stylesheet" href="/css/chat.css"><script src="/auth-config.js"></script><script src="/js/http.js"></script><script src="/js/presentation.js"></script><script src="/js/event_setup.js"></script><script src="/js/coordinator.js"></script>'
            if name == "participant.html":
                content = '<link rel="stylesheet" href="/css/style.css"><link rel="stylesheet" href="/css/chat.css"><script src="/auth-config.js"></script><script src="/js/http.js"></script><script src="/js/presentation.js"></script><script src="/js/participant.js"></script>'
            if name == "recorded-demo.html":
                content = '<link rel="stylesheet" href="/css/recorded.css"><a href="/#accepted-plan">Home</a><script src="/js/judge-state.js"></script><script src="/js/http.js"></script><script src="/js/recorded-demo.js"></script>'
            path.write_text(content, encoding="utf-8")

    def test_root_zip_paths_and_all_html_references_resolve(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "web"
            root.mkdir()
            self.make_site(root)
            (root / "auth-config.example.js").write_text("must not ship", encoding="utf-8")
            archive_path = Path(temp) / "site.zip"
            entries = PACKAGER.build_archive(root, archive_path)
            self.assertEqual(entries, PACKAGER.PUBLIC_FILES)
            with zipfile.ZipFile(archive_path) as archive:
                self.assertNotIn("auth-config.example.js", archive.namelist())
                self.assertTrue(all("\\" not in name for name in archive.namelist()))

    def test_missing_html_reference_rejects_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "web"
            root.mkdir()
            self.make_site(root)
            (root / "coordinator.html").write_text('<script src="/js/missing.js"></script>', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "references missing"):
                PACKAGER.build_archive(root, Path(temp) / "site.zip")

    def test_auth_configuration_rejects_secret_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "web"
            root.mkdir()
            self.make_site(root)
            (root / "auth-config.js").write_text('window.config = { clientSecret: "no" };', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "secret or token"):
                PACKAGER.build_archive(root, Path(temp) / "site.zip")

    def test_public_root_cannot_reference_local_mutation_routes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "web"
            root.mkdir()
            self.make_site(root)
            (root / "index.html").write_text('<a href="/api/action">Try demo</a>', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "local-only endpoint"):
                PACKAGER.build_archive(root, Path(temp) / "site.zip")

    def test_internal_navigation_target_must_be_in_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "web"
            root.mkdir()
            self.make_site(root)
            (root / "index.html").write_text('<a href="/missing.html">Missing</a>', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "references missing"):
                PACKAGER.build_archive(root, Path(temp) / "site.zip")

    def test_next_export_keeps_generated_chunks_and_html_routes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "out"
            (root / "_next" / "static" / "chunks").mkdir(parents=True)
            (root / "_next" / "static" / "chunks" / "app.js").write_text("bundle", encoding="utf-8")
            (root / "auth-config.js").write_text("window.config = {};", encoding="utf-8")
            (root / "judge-evidence.json").write_text(json.dumps({"recording_type":"REAL_ENGINE_SYNTHETIC_EXECUTION", "execution_mode":"LOCAL_SYNTHETIC", "steps":[{}]}), encoding="utf-8")
            (root / "recorded-demo.html").write_text('<script src="/js/recorded-demo.js"></script>', encoding="utf-8")
            (root / "js").mkdir()
            (root / "js" / "recorded-demo.js").write_text("load()", encoding="utf-8")
            for name in ("index.html", "coordinator.html", "participant.html"):
                (root / name).write_text('<script src="/_next/static/chunks/app.js"></script>', encoding="utf-8")
            archive_path = Path(temp) / "next.zip"
            entries = PACKAGER.build_archive(root, archive_path)
            self.assertIn("_next/static/chunks/app.js", entries)
            self.assertIn("coordinator.html", entries)
            self.assertIn("participant.html", entries)

    def test_next_export_rejects_environment_and_private_key_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "out"
            (root / "_next").mkdir(parents=True)
            for name in ("index.html", "coordinator.html", "participant.html", "recorded-demo.html", "auth-config.js", "judge-evidence.json"):
                (root / name).write_text("{}", encoding="utf-8")
            (root / ".env.production").write_text("PRIVATE=value", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Private or unnecessary"):
                PACKAGER.build_archive(root, Path(temp) / "unsafe.zip")


if __name__ == "__main__":
    unittest.main()
