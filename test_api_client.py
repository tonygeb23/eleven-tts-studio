import io
import json
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from eleven_tts_app import ElevenLabsClient, ElevenLabsError


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


def json_response(payload):
    return FakeResponse(json.dumps(payload).encode("utf-8"))


class ElevenLabsClientTests(unittest.TestCase):
    def setUp(self):
        self.client = ElevenLabsClient("test-key")

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_voices_uses_current_endpoint(self, urlopen):
        urlopen.return_value = json_response({
            "voices": [{"voice_id": "voice-1", "name": "One"}],
            "has_more": False,
            "total_count": 1,
            "next_page_token": None,
        })

        voices = self.client.list_voices()

        self.assertEqual(voices, [{"voice_id": "voice-1", "name": "One"}])
        request = urlopen.call_args.args[0]
        parsed = urllib.parse.urlsplit(request.full_url)
        self.assertEqual(parsed.path, "/v2/voices")
        self.assertEqual(
            urllib.parse.parse_qs(parsed.query),
            {"page_size": ["100"], "include_total_count": ["false"]},
        )
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 60)

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_voices_follows_every_page(self, urlopen):
        urlopen.side_effect = [
            json_response({
                "voices": [{"voice_id": "voice-1"}],
                "has_more": True,
                "total_count": 2,
                "next_page_token": "page-2",
            }),
            json_response({
                "voices": [{"voice_id": "voice-2"}],
                "has_more": False,
                "total_count": 2,
                "next_page_token": None,
            }),
        ]

        voices = self.client.list_voices()

        self.assertEqual(
            voices, [{"voice_id": "voice-1"}, {"voice_id": "voice-2"}])
        second_request = urlopen.call_args_list[1].args[0]
        second_query = urllib.parse.parse_qs(
            urllib.parse.urlsplit(second_request.full_url).query)
        self.assertEqual(second_query["next_page_token"], ["page-2"])
        self.assertEqual(second_query["page_size"], ["100"])

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_voices_accepts_an_empty_result(self, urlopen):
        urlopen.return_value = json_response({
            "voices": [],
            "has_more": False,
            "total_count": 0,
            "next_page_token": None,
        })

        self.assertEqual(self.client.list_voices(), [])

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_voices_rejects_an_invalid_page_shape(self, urlopen):
        urlopen.return_value = json_response({
            "voices": {},
            "has_more": "false",
        })

        with self.assertRaisesRegex(ElevenLabsError, "Invalid voice list"):
            self.client.list_voices()

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_voices_rejects_invalid_voice_entries(self, urlopen):
        for voice in (None, {"name": "Missing ID"}, {"voice_id": ""}):
            with self.subTest(voice=voice):
                urlopen.return_value = json_response({
                    "voices": [voice],
                    "has_more": False,
                    "total_count": 1,
                    "next_page_token": None,
                })

                with self.assertRaisesRegex(
                        ElevenLabsError, "Invalid voice list"):
                    self.client.list_voices()

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_voices_rejects_missing_pagination_token(self, urlopen):
        urlopen.return_value = json_response({
            "voices": [],
            "has_more": True,
            "total_count": 1,
            "next_page_token": None,
        })

        with self.assertRaisesRegex(ElevenLabsError, "pagination"):
            self.client.list_voices()

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_voices_rejects_repeated_pagination_token(self, urlopen):
        urlopen.side_effect = [
            json_response({
                "voices": [],
                "has_more": True,
                "total_count": 2,
                "next_page_token": "same-token",
            }),
            json_response({
                "voices": [],
                "has_more": True,
                "total_count": 2,
                "next_page_token": "same-token",
            }),
        ]

        with self.assertRaisesRegex(ElevenLabsError, "pagination"):
            self.client.list_voices()

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_voices_does_not_return_a_partial_result(self, urlopen):
        urlopen.side_effect = [
            json_response({
                "voices": [{"voice_id": "voice-1"}],
                "has_more": True,
                "total_count": 2,
                "next_page_token": "page-2",
            }),
            urllib.error.URLError("offline"),
        ]

        with self.assertRaisesRegex(ElevenLabsError, "Network error: offline"):
            self.client.list_voices()
        self.assertEqual(urlopen.call_count, 2)

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_voices_rejects_invalid_json(self, urlopen):
        urlopen.return_value = FakeResponse(b"not JSON")

        with self.assertRaisesRegex(ElevenLabsError, "Invalid voice list"):
            self.client.list_voices()

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_models_requires_a_list(self, urlopen):
        urlopen.return_value = json_response({"models": []})

        with self.assertRaisesRegex(ElevenLabsError, "Invalid model list"):
            self.client.list_models()

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_models_rejects_invalid_model_entries(self, urlopen):
        for model in (None, {"name": "Missing ID"}, {"model_id": ""}):
            with self.subTest(model=model):
                urlopen.return_value = json_response([model])

                with self.assertRaisesRegex(
                        ElevenLabsError, "Invalid model list"):
                    self.client.list_models()

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_list_models_uses_the_current_v1_endpoint(self, urlopen):
        urlopen.return_value = json_response([{"model_id": "eleven_v3"}])

        self.assertEqual(
            self.client.list_models(), [{"model_id": "eleven_v3"}])
        request = urlopen.call_args.args[0]
        self.assertEqual(
            urllib.parse.urlsplit(request.full_url).path, "/v1/models")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 60)

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_check_key_uses_the_current_subscription_endpoint(self, urlopen):
        urlopen.return_value = json_response({"status": "active"})

        self.assertEqual(self.client.check_key(), {"status": "active"})
        request = urlopen.call_args.args[0]
        self.assertEqual(
            urllib.parse.urlsplit(request.full_url).path,
            "/v1/user/subscription",
        )

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_http_error_keeps_api_message(self, urlopen):
        urlopen.side_effect = urllib.error.HTTPError(
            "https://api.elevenlabs.io/v2/voices",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"detail":{"message":"Invalid API key"}}'),
        )

        with self.assertRaisesRegex(
                ElevenLabsError, "Server error 401: Invalid API key"):
            self.client.list_voices()

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_network_error_is_human_readable(self, urlopen):
        urlopen.side_effect = urllib.error.URLError("offline")

        with self.assertRaisesRegex(ElevenLabsError, "Network error: offline"):
            self.client.list_models()

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_text_to_speech_uses_v1_contract_and_240_second_timeout(
            self, urlopen):
        urlopen.return_value = FakeResponse(b"mp3 bytes")
        settings = {
            "stability": 0.5,
            "similarity_boost": 0.75,
            "style": 0.0,
            "use_speaker_boost": True,
        }

        audio = self.client.text_to_speech(
            "voice/id", "Hello", "eleven_multilingual_v2", settings)

        self.assertEqual(audio, b"mp3 bytes")
        request = urlopen.call_args.args[0]
        parsed = urllib.parse.urlsplit(request.full_url)
        self.assertEqual(parsed.path, "/v1/text-to-speech/voice%2Fid")
        self.assertEqual(
            urllib.parse.parse_qs(parsed.query),
            {"output_format": ["mp3_44100_128"]},
        )
        self.assertEqual(request.method, "POST")
        self.assertEqual(
            json.loads(request.data),
            {
                "text": "Hello",
                "model_id": "eleven_multilingual_v2",
                "voice_settings": settings,
            },
        )
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 240)

    @mock.patch("eleven_tts_app.urllib.request.urlopen")
    def test_text_to_speech_rejects_an_invalid_voice_id(self, urlopen):
        for voice_id in (None, ""):
            with self.subTest(voice_id=voice_id):
                with self.assertRaisesRegex(ElevenLabsError, "Invalid voice ID"):
                    self.client.text_to_speech(
                        voice_id, "Hello", "eleven_multilingual_v2", {})
        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
