import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from minimax_video import generate_minimax_video


class MiniMaxVideoTests(unittest.TestCase):
    def setUp(self):
        self.output = tempfile.TemporaryDirectory()
        self.addCleanup(self.output.cleanup)
        self._start(patch.dict(os.environ, {"MINIMAX_API_KEY": "test-key", "MINIMAX_VIDEO_REGION": "cn"}))

    def _start(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def generate(self, duration=5):
        return generate_minimax_video("A moving train", duration, "16:9", self.output.name, 2)

    def response(self, data):
        return httpx.Response(200, json=data, request=httpx.Request("GET", "https://example.org"))

    def test_create_poll_and_download(self):
        with patch("minimax_video.httpx.Client") as client, patch("minimax_video.httpx.stream") as stream:
            api = client.return_value.__enter__.return_value
            api.post.return_value = self.response({"task_id": "123"})
            url = "https://example.org/video.mp4"
            api.get.side_effect = [
                self.response({"task": {"status": "queued"}}),
                self.response({"task": {"status": "succeeded", "content": {"url": url}}}),
            ]
            stream.return_value.__enter__.return_value = httpx.Response(
                200, content=b"video", request=httpx.Request("GET", url)
            )
            with patch("minimax_video.time.sleep"):
                result = Path(self.generate())
            self.assertEqual(result.read_bytes(), b"video")
            self.assertEqual(result.suffix, ".mp4")
            self.assertEqual(client.call_args.kwargs["base_url"], "https://api.minimaxi.com")
            self.assertEqual(client.call_args.kwargs["headers"], {"Authorization": "Bearer test-key"})
            api.post.assert_called_once_with("/v2/video_generation", json={
                "model": "MiniMax-H3", "content": [{"type": "text", "text": "A moving train"}],
                "resolution": "2K", "duration": 5, "ratio": "16:9",
            })
            self.assertEqual(api.get.call_count, 2)
            api.get.assert_called_with("/v2/query/video_generation/123")
            stream.assert_called_once_with("GET", url, timeout=120)

    def test_invalid_duration_is_rejected_before_submission(self):
        with patch("minimax_video.httpx.Client") as client, self.assertRaisesRegex(ValueError, "4 to 15"):
            self.generate(duration=3)
        client.assert_not_called()

    def test_failed_task_has_no_download_or_resubmission(self):
        with patch("minimax_video.httpx.Client") as client, patch("minimax_video.httpx.stream") as stream:
            api = client.return_value.__enter__.return_value
            api.post.return_value = self.response({"task_id": "123"})
            api.get.return_value = self.response({"task": {"status": "failed"}})
            with self.assertRaisesRegex(ValueError, "123.*failed"):
                self.generate()
            api.post.assert_called_once()
            stream.assert_not_called()
        self.assertEqual(list(Path(self.output.name).iterdir()), [])


class StoryboardVideoTests(unittest.TestCase):
    def test_selected_mode_saves_a_text_only_shot_without_a_local_engine(self):
        import app
        from models import Shot, StoryboardProject

        shot = Shot(description="A moving train")
        project = StoryboardProject(shots=[shot])
        with tempfile.TemporaryDirectory() as output, patch.object(app, "current_project", project), \
             patch.object(app, "get_ai_service", side_effect=AssertionError("Unexpected local connection")), \
             patch.object(app, "auto_save_project") as save, patch.object(app, "generate_minimax_video") as generate:
            path = Path(output) / "clip.mp4"
            path.write_bytes(b"video")
            generate.return_value = str(path)
            app.generate_all_videos_with_cli(app.MINIMAX_VIDEO_MODE, "", "5", "", [], [], None)
            self.assertEqual(shot.output_video, str(path))
            self.assertEqual(app.get_video_for_preview(1), str(path))
            self.assertEqual(generate.call_args.args[:3], ("A moving train", 5, "16:9"))
            self.assertTrue(app.get_video_shot_choices())
            save.assert_called_once()

    def test_references_rejected_before_submission(self):
        import app
        from models import Shot, StoryboardProject

        project = StoryboardProject(shots=[Shot(description="A moving train")])
        with patch.object(app, "current_project", project), patch.object(app, "generate_minimax_video") as generate:
            status, path = app.generate_video_from_shot(1, app.MINIMAX_VIDEO_MODE, "", "5", "", ["ref"], [], None)
            self.assertIn("Remove reference files", status)
            self.assertIsNone(path)
            generate.assert_not_called()
