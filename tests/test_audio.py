from clockcli.audio import RingProfile, render_pcm, ring_profile
from clockcli.config import Config


def test_render_pcm_length_is_two_bytes_per_sample():
    profile = RingProfile(0, 1.0, 660.0, 0.25, 0.9)
    pcm = render_pcm(0, 1000, 44100, profile)
    assert len(pcm) == 2000  # s16 mono


def test_fade_in_amplitude_is_monotonic_then_full():
    cfg = Config(fade_in_seconds=8.0, escalate_notify_seconds=30.0)
    a0 = ring_profile(0.0, cfg).amplitude
    a4 = ring_profile(4.0, cfg).amplitude
    a8 = ring_profile(8.0, cfg).amplitude
    assert a0 < a4 < a8
    assert a0 >= 0.08          # starts quiet but audible
    assert abs(a8 - 1.0) < 1e-6  # reaches full volume by end of fade


def test_stages_advance_with_time():
    cfg = Config(escalate_notify_seconds=30.0, escalate_speak_seconds=60.0)
    assert ring_profile(5.0, cfg).stage == 0
    assert ring_profile(45.0, cfg).stage == 1
    assert ring_profile(90.0, cfg).stage == 2


def test_later_stages_are_more_urgent():
    cfg = Config()
    calm = ring_profile(5.0, cfg)
    urgent = ring_profile(90.0, cfg)
    assert urgent.beep_period < calm.beep_period  # beeps get closer together
