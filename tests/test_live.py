import copy

import numpy as np

from callnotes.config import DEFAULTS
from callnotes.live import AudioBuffer, LiveTranscriber, find_cut, keep_new
from callnotes.recorder import Resampler, dbfs
from callnotes.transcriber import RATE, Segment

CFG = copy.deepcopy(DEFAULTS)


def tone(seconds, amp=0.3):
    t = np.arange(int(seconds * RATE)) / RATE
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_audio_buffer_reads_and_pads():
    b = AudioBuffer()
    b.append(tone(2))
    b.append_silence(RATE)
    assert abs(b.duration - 3.0) < 1e-6
    a = b.read(1.5, 4.0)                      # passa do fim: completa com silêncio
    assert len(a) == int(2.5 * RATE) and np.abs(a[-RATE:]).max() == 0


def test_cut_falls_on_silence():
    audio = np.concatenate([tone(27), np.zeros(int(0.6 * RATE), np.float32), tone(10)])
    cut = find_cut([audio], base=100.0, min_s=25, max_s=35)
    assert 127.0 <= cut <= 127.6


def test_overlap_keeps_only_new_segments():
    segs = [Segment(29.0, 30.2, "mic", "repetido"), Segment(30.5, 33, "mic", "novo")]
    assert [s.text for s in keep_new(segs, 30.0)] == ["novo"]
    assert [s.text for s in keep_new([Segment(29.8, 31.0, "mic", "fronteira")], 30.0)] == ["fronteira"]


class FakeTranscriber:
    """Devolve uma fala por segundo de áudio "falado" (com energia)."""

    def __init__(self):
        self.calls = []

    def transcribe_array(self, audio, channel, offset=0.0):
        self.calls.append((channel, offset, len(audio) / RATE))
        out = []
        for i in range(int(len(audio) / RATE)):
            sl = audio[i * RATE:(i + 1) * RATE]
            if sl.size and np.abs(sl).max() > 0.05:
                out.append(Segment(offset + i, offset + i + 0.9, channel, f"{channel} {int(offset + i)}"))
        return out


def test_live_transcriber_blocks_and_final_flush():
    mic, system = AudioBuffer(), AudioBuffer()
    mic.append(tone(70))
    system.append(np.concatenate([np.zeros(RATE * 40, np.float32), tone(30)]))
    got = []
    lt = LiveTranscriber(FakeTranscriber(), {"mic": mic, "system": system}, CFG, got.extend)
    first = lt.process_block()
    assert 25 <= lt.cursor <= 35 and first
    lt.process_block()
    segs = lt.finish()
    assert lt.cursor == 70.0
    starts = [s.start for s in segs if s.channel == "mic"]
    assert all(b - a >= 0.9 for a, b in zip(starts, starts[1:]))      # sem duplicar na sobreposição
    assert starts[0] == 0 and starts[-1] >= 67 and len(starts) >= 68  # sem perder nas fronteiras
    assert any(s.channel == "system" for s in segs) and got == segs
    assert lt.last_speech_at >= 68


def test_resampler_48k_and_44k():
    x48 = (np.sin(np.arange(48000) / 10) * 10000).astype(np.int16)
    r = Resampler(48000, 1)
    out = np.concatenate([r(x48[:1000].tobytes()), r(x48[1000:].tobytes())])
    assert abs(len(out) - 16000) <= 1
    st = np.repeat((np.sin(np.arange(44100) / 10) * 10000).astype(np.int16), 2)
    r2 = Resampler(44100, 2)
    out2 = np.concatenate([r2(st[i:i + 4410].tobytes()) for i in range(0, len(st), 4410)])
    assert abs(len(out2) - 16000) <= 2
    assert dbfs(np.zeros(10, np.float32)) == -120.0 and dbfs(tone(0.1, 1.0)) > -4
