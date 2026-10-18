import pytest

from domains.catalog.refresh import step_progress


@pytest.fixture(autouse=True)
def reset_progress_state():
    with step_progress._lock:
        step_progress._states.clear()
        step_progress._running_keys.clear()
    yield
    with step_progress._lock:
        step_progress._states.clear()
        step_progress._running_keys.clear()


def test_image_download_can_start_during_thumbnail_or_embedding_work():
    assert step_progress.try_start("generate_thumbnails")
    assert step_progress.try_start("update_embeddings")
    assert step_progress.try_start("scrape_images")


def test_import_and_full_refresh_remain_exclusive():
    assert step_progress.try_start("scrape_images")
    assert not step_progress.try_start("import_html")
    assert not step_progress.try_start("__all__")

    step_progress.finish("scrape_images")
    assert step_progress.try_start("import_html")
    assert not step_progress.try_start("scrape_images")
