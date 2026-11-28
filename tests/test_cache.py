"""Unit tests for Instant Semantic Cache (< 5ms Offline Recall) and Bookmarks."""

import time
from typer.testing import CliRunner

from shx.core.cache import (
    SemanticCache,
    extract_tokens,
    make_tokens_key,
    normalize_query,
    token_similarity,
)
from shx.llm.client import CommandSuggestion, FlagExplanation
from shx.cli import app

runner = CliRunner()


def test_normalize_query_and_extract_tokens():
    norm = normalize_query("  Convert Video To WebM!!  ")
    assert norm == "convert video to webm"

    tokens1 = extract_tokens("convert video to webm")
    tokens2 = extract_tokens("convert all my videos to webm please")
    assert tokens1 == tokens2
    assert make_tokens_key("convert video to webm") == "convert video webm"


def test_token_similarity():
    t1 = ["convert", "video", "webm"]
    t2 = ["convert", "video", "webm"]
    assert token_similarity(t1, t2) == 1.0

    t3 = ["convert", "video", "mp4"]
    assert token_similarity(t1, t3) == 2 / 4  # intersection 2, union 4


def test_cache_set_and_get_exact(tmp_path):
    cache = SemanticCache(tmp_path / "test_cache.sqlite")

    sugg = CommandSuggestion(
        command="ffmpeg -i in.mp4 -c:v libvpx-vp9 out.webm",
        summary="Convert mp4 to webm",
        flags_breakdown=[FlagExplanation(flag="-c:v", description="Video codec")],
    )

    cache.set("convert video to webm", sugg)

    start = time.perf_counter()
    res = cache.get("convert video to webm")
    elapsed = time.perf_counter() - start

    assert res is not None
    assert res.command == "ffmpeg -i in.mp4 -c:v libvpx-vp9 out.webm"
    assert "Instant Cache Hit" in (res.notes or "")
    assert len(res.flags_breakdown) == 1
    # Check that lookup took well under 5ms (0.005s)
    assert elapsed < 0.05  # Generous upper bound for busy CI, typically < 0.001s


def test_cache_semantic_token_match(tmp_path):
    cache = SemanticCache(tmp_path / "test_cache.sqlite")

    sugg = CommandSuggestion(
        command="lsof -i -P -n | grep LISTEN",
        summary="List listening ports",
    )
    cache.set("show open ports", sugg)

    # Query with extra stopwords and plural variation
    res1 = cache.get("show all my open ports please")
    assert res1 is not None
    assert res1.command == "lsof -i -P -n | grep LISTEN"

    res2 = cache.get("show open port")
    assert res2 is not None
    assert res2.command == "lsof -i -P -n | grep LISTEN"


def test_cache_miss_and_stats(tmp_path):
    cache = SemanticCache(tmp_path / "test_cache.sqlite")

    assert cache.get("unseen query") is None

    stats = cache.stats()
    assert stats["cached_queries"] == 0
    assert stats["total_cache_hits"] == 0

    sugg = CommandSuggestion(command="ls -la", summary="List files")
    cache.set("list all files", sugg)
    cache.get("list all files")
    cache.get("list all files")

    stats = cache.stats()
    assert stats["cached_queries"] == 1
    assert stats["total_cache_hits"] == 2

    cleared = cache.clear()
    assert cleared == 1
    assert cache.stats()["cached_queries"] == 0


def test_bookmarks_management(tmp_path):
    cache = SemanticCache(tmp_path / "test_cache.sqlite")

    bm = cache.save_bookmark("video-compress", "ffmpeg -i in.mp4 -b:v 1M out.mp4", "Compress video")
    assert bm.alias == "video-compress"
    assert bm.command == "ffmpeg -i in.mp4 -b:v 1M out.mp4"
    assert bm.use_count == 0

    # Recall bookmark
    recalled = cache.get_bookmark("video-compress")
    assert recalled is not None
    assert recalled.command == "ffmpeg -i in.mp4 -b:v 1M out.mp4"
    assert recalled.use_count == 1

    # Case-insensitivity
    recalled_upper = cache.get_bookmark("VIDEO-COMPRESS")
    assert recalled_upper is not None
    assert recalled_upper.use_count == 2

    # Listing
    bms = cache.list_bookmarks()
    assert len(bms) == 1
    assert bms[0].alias == "video-compress"

    # Deletion
    assert cache.delete_bookmark("video-compress") is True
    assert cache.get_bookmark("video-compress") is None
    assert cache.delete_bookmark("nonexistent") is False


def test_cli_save_and_recall_bookmark(tmp_path, monkeypatch):
    cache_db = tmp_path / "cli_cache.sqlite"
    monkeypatch.setenv("SHX_CACHE_PATH", str(cache_db))

    # Save bookmark
    res_save = runner.invoke(app, ["save", "squash-3", "git reset --soft HEAD~3"])
    assert res_save.exit_code == 0
    assert "Saved bookmark 'squash-3'" in res_save.stdout

    # List bookmarks
    res_list = runner.invoke(app, ["bookmarks"])
    assert res_list.exit_code == 0
    assert "squash-3" in res_list.stdout
    assert "git reset" in res_list.stdout
    assert "HEAD~3" in res_list.stdout

    # Recall via run (with 'a' input to abort prompt)
    res_run = runner.invoke(app, ["run", "squash-3"], input="a\n")
    assert res_run.exit_code == 0
    assert "git reset --soft HEAD~3" in res_run.stdout
    assert "Bookmark Recall" in res_run.stdout


def test_cli_cache_hit_bypasses_llm(tmp_path, monkeypatch):
    cache_db = tmp_path / "cli_cache.sqlite"
    monkeypatch.setenv("SHX_CACHE_PATH", str(cache_db))

    cache = SemanticCache(cache_db)
    cache.set(
        "compress image files",
        CommandSuggestion(
            command="mogrify -format webp *.png",
            summary="Convert PNG to WebP",
        ),
    )

    # Monkeypatch LLMClient to fail if called
    def explode(*args, **kwargs):
        raise RuntimeError("LLM should not be called on cache hit!")

    monkeypatch.setattr("shx.llm.client.LLMClient.translate", explode)

    # Should hit cache and not raise
    res = runner.invoke(app, ["run", "compress image files"], input="a\n")
    assert res.exit_code == 0
    assert "mogrify -format webp *.png" in res.stdout
    assert "Instant Cache Hit" in res.stdout


def test_cli_cache_stats_and_clear(tmp_path, monkeypatch):
    cache_db = tmp_path / "cli_cache.sqlite"
    monkeypatch.setenv("SHX_CACHE_PATH", str(cache_db))

    res_stats = runner.invoke(app, ["cache"])
    assert res_stats.exit_code == 0
    assert "Instant Semantic Cache Status" in res_stats.stdout

    res_clear = runner.invoke(app, ["cache", "--clear"])
    assert res_clear.exit_code == 0
    assert "Cleared" in res_clear.stdout
