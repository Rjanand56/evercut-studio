"""AI services for EverCut Studio.

Offline-first modules:
- speech: transcription, captioning, TTS (via faster-whisper, SAPI)
- analysis: video/audio analysis (silence, scenes, beats, highlights)
- director: creative assist (auto captions, storyboard, smart cut, highlight reel)
- cli: MCP JSON-RPC server for external LLM agent integration
"""

__all__ = ["speech", "analysis", "director", "cli"]