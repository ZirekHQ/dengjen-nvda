import update_dengjen_tts as updater
from tests.build_tools.grpc_support import PROTO, REPO_ROOT, committed, sha


def test_committed_proto_matches_the_pinned_checksum():
    pinned = updater.read_proto_digest(REPO_ROOT / "dengjen-tts.lock")
    assert sha(committed(PROTO)) == pinned
