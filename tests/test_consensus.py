from lumiolpr.consensus import ConsensusTracker


def make(frames=3, conf=0.75, cooldown=120.0):
    return ConsensusTracker(frames_required=frames, min_confidence=conf,
                            cooldown_seconds=cooldown)


def test_requires_consensus_frames():
    t = make(frames=3)
    assert t.feed("M123456", 0.9, now=0.0) is None
    assert t.feed("M123456", 0.9, now=0.2) is None
    hit = t.feed("M123456", 0.9, now=0.4)
    assert hit is not None
    assert hit.plate == "M123456"
    assert hit.confidence > 0.8


def test_low_confidence_never_emits():
    t = make(frames=2, conf=0.75)
    assert t.feed("M123456", 0.5, now=0.0) is None
    assert t.feed("M123456", 0.5, now=0.2) is None
    assert t.feed("M123456", 0.5, now=0.4) is None


def test_cooldown_suppresses_repeat():
    t = make(frames=2, cooldown=120.0)
    t.feed("M123456", 0.9, now=0.0)
    assert t.feed("M123456", 0.9, now=0.2) is not None
    # same car still in view a minute later
    t.feed("M123456", 0.9, now=60.0)
    assert t.feed("M123456", 0.9, now=60.2) is None
    # after cooldown it may fire again
    t.feed("M123456", 0.9, now=121.0)
    assert t.feed("M123456", 0.9, now=121.2) is not None


def test_different_plates_tracked_independently():
    t = make(frames=2)
    t.feed("M123456", 0.9, now=0.0)
    t.feed("B98765", 0.9, now=0.1)
    assert t.feed("M123456", 0.9, now=0.2) is not None
    assert t.feed("B98765", 0.9, now=0.3) is not None


def test_stale_reads_fall_out_of_window():
    t = make(frames=3)
    t.feed("M123456", 0.9, now=0.0)
    t.feed("M123456", 0.9, now=1.0)
    # 30s gap: earlier reads expired from the 10s window
    assert t.feed("M123456", 0.9, now=31.0) is None


def test_clear_window_resets_votes_but_not_cooldown():
    t = make(frames=2, cooldown=120.0)
    t.feed("M123456", 0.9, now=0.0)
    assert t.feed("M123456", 0.9, now=0.2) is not None
    t.clear_window()
    t.feed("M123456", 0.9, now=1.0)
    assert t.feed("M123456", 0.9, now=1.2) is None  # still cooling down
