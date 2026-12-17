"""Voice command state machine for the desktop agent.

States: READY -> LISTENING -> UNDERSTANDING -> WORKING -> RESULT -> READY.

Safety rules encoded here (tested in tests/test_voice_command.py):
- the wake word only opens the microphone; it never executes anything;
- a second wake word interrupts a spoken response and starts a new request;
- "stop" ends listening immediately, discarding captured audio;
- a resolved command is always shown for confirmation before work starts;
- request_write() can stage a write request but never approves one: the
  guarded commit path still requires explicit human approval.

Wake detection itself runs on the desktop CPU (a small local detector); this
module is the state logic around it, independent of audio hardware.
"""

from __future__ import annotations

from dataclasses import dataclass, field

STATES = ("READY", "LISTENING", "UNDERSTANDING", "WORKING", "RESULT")


class VoiceStateError(RuntimeError):
    """An event that is not allowed in the current state."""


@dataclass
class ResolvedCommand:
    """What the agent understood, bound to live CVAT context."""

    action: str  # e.g. "suggest", "next_range", "write_request"
    task_id: int
    frame_start: int = 0
    frame_end: int = 0
    labels: tuple[str, ...] = ()
    transcript: str = ""
    confidence: float = 0.0


@dataclass
class VoiceSession:
    wake_word: str = "sentinel"
    state: str = "READY"
    transcript: str = ""
    pending: ResolvedCommand | None = None
    last_result: str = ""
    history: list[tuple[str, str]] = field(default_factory=list)

    def _to(self, state: str, event: str) -> None:
        if state not in STATES:
            raise VoiceStateError(f"unknown state {state}")
        self.history.append((self.state, event))
        self.state = state

    # -- events ----------------------------------------------------------
    def heard_wake_word(self) -> None:
        """Wake word: open the mic, or interrupt speech and start over."""
        if self.state == "READY":
            self._to("LISTENING", "wake")
        elif self.state == "RESULT":
            self._to("LISTENING", "wake_again")
        elif self.state in ("LISTENING", "UNDERSTANDING", "WORKING"):
            self._to("LISTENING", "wake_interrupt")
        self.transcript = ""
        self.pending = None

    def heard_speech(self, text: str) -> None:
        if self.state != "LISTENING":
            raise VoiceStateError(f"cannot capture speech in {self.state}")
        if "stop" in text.lower().split():
            self.stop()
            return
        self.transcript = (self.transcript + " " + text).strip()

    def stop(self) -> None:
        """End listening immediately; captured audio is discarded."""
        self.transcript = ""
        self.pending = None
        self._to("READY", "stop")

    def resolve(self, command: ResolvedCommand) -> None:
        if self.state != "LISTENING":
            raise VoiceStateError(f"cannot resolve in {self.state}")
        if not command.transcript:
            command.transcript = self.transcript
        self.pending = command
        self._to("UNDERSTANDING", "resolved")

    def confirm(self) -> ResolvedCommand:
        """The human confirmed the action card; work may start."""
        if self.state != "UNDERSTANDING" or self.pending is None:
            raise VoiceStateError("nothing to confirm")
        self._to("WORKING", "confirmed")
        return self.pending

    def reject(self) -> None:
        if self.state != "UNDERSTANDING":
            raise VoiceStateError("nothing to reject")
        self.pending = None
        self._to("READY", "rejected")

    def finish(self, result: str) -> None:
        if self.state != "WORKING":
            raise VoiceStateError(f"cannot finish in {self.state}")
        self.last_result = result
        self._to("RESULT", "finished")

    def request_write(self, command: ResolvedCommand) -> str:
        """Voice can only *request* a write; it never approves one."""
        if command.action != "write_request":
            return command.action
        return "WRITE_PENDING_APPROVAL: a human must approve the commit in the review dialog"