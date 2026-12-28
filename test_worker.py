import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import worker

class TestWorker(unittest.TestCase):
    def test_verification(self):
        for provider in ("tikfollowers", "tikfames", "leofame"):
            for response in (RuntimeError("human_check"), {"code":"human_check"}):
                client = Mock()
                client.send_follow.side_effect = [response]
                fake = SimpleNamespace(ApiError=ValueError,
                    Tik=Mock(return_value=client), LeofameTik=Mock(return_value=client),
                    PROVIDERS={provider: {"base":"https://example.invalid"}})
                with patch.dict("sys.modules", {"fl":fake}):
                    note, _, pause = worker.run("test", provider)
                self.assertTrue(pause)
                self.assertIn("xác minh",note)
                client.send_follow.assert_called_once_with("test")

if __name__ == "__main__":
    unittest.main()
