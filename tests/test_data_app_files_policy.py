import pytest

from src.data_apps import files

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
GIF = b"GIF89a" + b"\x00" * 16
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 "
AVIF = b"\x00\x00\x00\x1cftypavif" + b"\x00" * 8
ICO = b"\x00\x00\x01\x00" + b"\x00" * 16
PDF = b"%PDF-1.7\n"
SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"></svg>'


class TestNormalizePath:
    @pytest.mark.parametrize(
        "raw",
        ["a.png", "img/a.png", "a/b/c/d.png", "My_File-1.v2.png", "0/1.png"],
    )
    def test_accepts_safe_relative_paths(self, raw):
        assert files.normalize_path(raw) == raw

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "/a.png",
            "a/",
            "a//b.png",
            "../a.png",
            "a/../b.png",
            "./a.png",
            "a/./b.png",
            "..",
            ".hidden.png",
            "a/.hidden.png",
            "a\\b.png",
            "a b.png",
            "a%2Fb.png",
            "a\x00.png",
            "ä.png",
            "a:b.png",
            None,
            123,
        ],
    )
    def test_rejects_unsafe_paths(self, raw):
        with pytest.raises(files.FileError) as exc:
            files.normalize_path(raw)
        assert exc.value.code == "invalid_path"

    def test_rejects_overlong_path_segment_and_depth(self):
        with pytest.raises(files.FileError):
            files.normalize_path("a" * 101 + ".png")
        with pytest.raises(files.FileError):
            files.normalize_path("/".join(["a"] * 17) + ".png")
        with pytest.raises(files.FileError):
            files.normalize_path(("a/" * 100) + "x.png")

    def test_prefix_may_be_empty_or_trailing_slash(self):
        assert files.normalize_prefix(None) == ""
        assert files.normalize_prefix("") == ""
        assert files.normalize_prefix("img/") == "img"
        with pytest.raises(files.FileError):
            files.normalize_prefix("../x")


class TestResolveContentType:
    def test_declared_allowed_type_with_params(self):
        assert files.resolve_content_type("image/PNG; charset=binary", "a.png") == "image/png"

    def test_generic_type_is_inferred_from_extension(self):
        assert files.resolve_content_type("application/octet-stream", "a.jpeg") == "image/jpeg"
        assert files.resolve_content_type(None, "x/a.csv") == "text/csv"

    def test_generic_type_with_unknown_extension_is_refused(self):
        with pytest.raises(files.FileError) as exc:
            files.resolve_content_type(None, "a.bin")
        assert exc.value.code == "content_type_not_allowed"

    @pytest.mark.parametrize(
        "declared,path",
        [
            ("text/html", "a.html"),
            ("application/javascript", "a.js"),
            ("image/vnd.djvu", "a.djvu"),
            ("video/mp4", "a.mp4"),
        ],
    )
    def test_types_off_the_allowlist_are_refused(self, declared, path):
        with pytest.raises(files.FileError) as exc:
            files.resolve_content_type(declared, path)
        assert exc.value.code == "content_type_not_allowed"

    def test_extension_must_agree_with_the_type(self):
        with pytest.raises(files.FileError) as exc:
            files.resolve_content_type("image/png", "a.svg")
        assert exc.value.code == "content_type_mismatch"
        with pytest.raises(files.FileError):
            files.resolve_content_type("image/png", "a")
        with pytest.raises(files.FileError):
            files.resolve_content_type("text/plain", "a.html")

    def test_html_extension_is_never_storable(self):
        for declared in ("text/plain", "application/octet-stream", None, "text/html"):
            with pytest.raises(files.FileError):
                files.resolve_content_type(declared, "page.html")


class TestVerifyContent:
    @pytest.mark.parametrize(
        "media_type,data",
        [
            ("image/png", PNG),
            ("image/jpeg", JPEG),
            ("image/gif", GIF),
            ("image/webp", WEBP),
            ("image/avif", AVIF),
            ("image/x-icon", ICO),
            ("application/pdf", PDF),
            ("image/svg+xml", SVG),
            ("text/plain", b"hello"),
            ("text/csv", b"a,b\n1,2\n"),
            ("text/markdown", "# héllo".encode()),
            ("application/json", b'{"a": 1}'),
        ],
    )
    def test_matching_bytes_pass(self, media_type, data):
        files.verify_content(media_type, data)

    @pytest.mark.parametrize(
        "media_type,data",
        [
            ("image/png", JPEG),
            ("image/png", b"<html><script>alert(1)</script></html>"),
            ("image/jpeg", PNG),
            ("image/gif", b"GIF90a"),
            ("image/webp", b"RIFF\x00\x00\x00\x00WAVE"),
            ("image/avif", PNG),
            ("application/pdf", b"<html>"),
            ("image/svg+xml", b"<html><svg></svg></html>"),
            ("image/svg+xml", PNG),
            ("text/plain", b"abc\x00def"),
            ("text/plain", b"\xff\xfe\xfa"),
            ("application/json", b"{not json"),
        ],
    )
    def test_mismatching_bytes_are_refused(self, media_type, data):
        with pytest.raises(files.FileError) as exc:
            files.verify_content(media_type, data)
        assert exc.value.code == "content_type_mismatch"

    def test_empty_body_is_refused(self):
        with pytest.raises(files.FileError) as exc:
            files.verify_content("image/png", b"")
        assert exc.value.code == "empty_file"


class TestServingHeaders:
    def test_raster_image_is_inline_but_always_hardened(self):
        h = files.serving_headers("image/png", "img/a.png", "ab" * 32)
        assert h["Content-Type"] == "image/png"
        assert h["X-Content-Type-Options"] == "nosniff"
        assert h["Content-Security-Policy"] == "sandbox"
        assert "Content-Disposition" not in h
        assert h["ETag"] == '"' + "ab" * 32 + '"'
        assert h["Cache-Control"] == "private, no-cache"

    @pytest.mark.parametrize(
        "media_type", ["image/svg+xml", "application/pdf", "text/plain", "text/csv", "application/json"]
    )
    def test_everything_else_is_an_attachment(self, media_type):
        h = files.serving_headers(media_type, "d/file.x", "00" * 32)
        assert h["Content-Disposition"] == 'attachment; filename="file.x"'
        assert h["Content-Security-Policy"] == "sandbox"
        assert h["X-Content-Type-Options"] == "nosniff"

    def test_an_unknown_stored_type_is_never_reflected(self):
        h = files.serving_headers("text/html", "a.html", "00" * 32)
        assert h["Content-Type"] == "application/octet-stream"
        assert h["Content-Disposition"].startswith("attachment")

    def test_cache_ttl_unset_keeps_no_cache(self):
        h = files.serving_headers("image/png", "img/a.png", "ab" * 32, cache_ttl_s=0)
        assert h["Cache-Control"] == "private, no-cache"
        h = files.serving_headers("image/png", "img/a.png", "ab" * 32, cache_ttl_s=None)
        assert h["Cache-Control"] == "private, no-cache"

    def test_cache_ttl_set_still_revalidates(self):
        h = files.serving_headers("image/png", "img/a.png", "ab" * 32, cache_ttl_s=300)
        assert h["Cache-Control"] == "private, max-age=300, must-revalidate"
        assert h["ETag"] == '"' + "ab" * 32 + '"'

    def test_etag_matching(self):
        sha = "cd" * 32
        assert files.etag_matches(f'"{sha}"', sha)
        assert files.etag_matches(f'W/"{sha}"', sha)
        assert files.etag_matches('"zz", ' + f'"{sha}"', sha)
        assert files.etag_matches("*", sha)
        assert not files.etag_matches('"other"', sha)
        assert not files.etag_matches(None, sha)


class TestLimits:
    def test_defaults_and_overrides(self):
        d = files.FileLimits.from_config({})
        assert d.max_file_bytes == files.DEFAULT_MAX_FILE_BYTES
        o = files.FileLimits.from_config({"files_max_file_bytes": 5, "files_max_files_per_app": 2})
        assert (o.max_file_bytes, o.max_files_per_app) == (5, 2)

    @pytest.mark.parametrize("bad", [0, -1, "10", True, None, 1.5])
    def test_invalid_values_fall_back_to_defaults(self, bad):
        assert (
            files.FileLimits.from_config({"files_max_file_bytes": bad}).max_file_bytes == files.DEFAULT_MAX_FILE_BYTES
        )


def test_object_key_is_namespaced_per_app():
    assert files.object_key("app-1", "img/a.png") == "data-apps/app-1/files/img/a.png"
    assert files.app_object_prefix("app-1") == "data-apps/app-1/files/"
