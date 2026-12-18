"""Voice command state machine for the desktop agent.

States: OFF -> ARMED -> LISTENING -> TRANSCRIBING -> INTERPRETING -> WORKING
-> REVIEW -> VERIFIED / FAILED / CANCELLED (see ``STATES``).

Safety rules encoded here (tested in tests/test_voice_command.py):
- the wake word only opens the microphone; it never executes anything;
- a second wake word interrupts a spoken response and starts a new request;
- "stop" ends listening immediately, discarding captured audio;
- a resolved command is always shown for confirmation before work starts;
- ``verify`` records readback evidence: the UI may only show VERIFIED when
  the guarded write path reconciled the stored shapes;
- request_write() can stage a write request but never approves one: the
  guarded commit path still requires explicit human approval.

Wake detection itself runs on the desktop CPU (a small local detector); this
module is the state logic around it, independent of audio hardware.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Canonical ladder shared with docs/server-pilot-delivery-plan.md ("Voice and agent behavior").
STATES = ("OFF", "ARMED", "LISTENING", "TRANSCRIBING", "INTERPRETING", "WORKING", "REVIEW",
          "VERIFIED", "FAILED", "CANCELLED")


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
    context: object | None = None  # ContextSnapshot the command was resolved against


@dataclass
class VoiceSession:
    wake_word: str = "sentinel"
    state: str = "ARMED"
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
        if self.state == "ARMED":
            self._to("LISTENING", "wake")
        elif self.state in ("REVIEW", "VERIFIED", "FAILED", "CANCELLED"):
            self._to("LISTENING", "wake_again")
        elif self.state in ("LISTENING", "TRANSCRIBING", "INTERPRETING", "WORKING"):
            self._to("LISTENING", "wake_interrupt")
        self.transcript = ""
        self.pending = None

    def set_enabled(self, enabled: bool) -> None:
        """Voice can be switched off entirely; off means no capture at all."""
        if not enabled:
            self.transcript = ""
            self.pending = None
            self._to("OFF", "disabled")
        elif self.state == "OFF":
            self._to("ARMED", "enabled")

    def heard_speech(self, text: str) -> None:
        if self.state != "LISTENING":
            raise VoiceStateError(f"cannot capture speech in {self.state}")
        if "stop" in text.lower().split():
            self.stop()
            return
        self.transcript = (self.transcript + " " + text).strip()

    def transcribe(self) -> str:
        """Listening audio handed to server STT. The transcript is data, not authorization."""
        if self.state != "LISTENING":
            raise VoiceStateError(f"nothing to transcribe in {self.state}")
        self._to("TRANSCRIBING", "speech_end")
        return self.transcript

    def stop(self) -> None:
        """End listening immediately; captured audio is discarded."""
        self.transcript = ""
        self.pending = None
        self._to("ARMED" if self.state != "OFF" else "OFF", "stop")

    def resolve(self, command: ResolvedCommand) -> None:
        if self.state not in ("LISTENING", "TRANSCRIBING"):
            raise VoiceStateError(f"cannot resolve in {self.state}")
        if not command.transcript:
            command.transcript = self.transcript
        self.pending = command
        self._to("INTERPRETING", "resolved")

    def context_changed(self, current) -> bool:
        """Invalidate pending work if the CVAT context it was resolved against moved.

        Returns True when something was invalidated. The annotator must resolve
        the command again against the new context; nothing is re-targeted.
        """
        pending = self.pending
        if pending is None or pending.context is None:
            return False
        if not pending.context.superseded_by(current):
            return False
        self.pending = None
        self.transcript = ""
        if self.state in ("INTERPRETING", "WORKING", "REVIEW"):
            self._to("CANCELLED", "context_stale")
        return True

    def confirm(self) -> ResolvedCommand:
        """The human confirmed the action card; work may start."""
        if self.state != "INTERPRETING" or self.pending is None:
            raise VoiceStateError("nothing to confirm")
        self._to("WORKING", "confirmed")
        return self.pending

    def reject(self) -> None:
        if self.state != "INTERPRETING":
            raise VoiceStateError("nothing to reject")
        self.pending = None
        self._to("ARMED", "rejected")

    def finish(self, result: str) -> None:
        if self.state != "WORKING":
            raise VoiceStateError(f"cannot finish in {self.state}")
        self.last_result = result
        self._to("REVIEW", "finished")

    def verify(self, ok: bool) -> None:
        """A CVAT write is verified only by readback, never by the agent's claim."""
        if self.state != "REVIEW":
            raise VoiceStateError(f"nothing to verify in {self.state}")
        self._to("VERIFIED" if ok else "FAILED", "readback")

    def cancel(self) -> None:
        if self.state not in ("WORKING", "INTERPRETING"):
            raise VoiceStateError(f"nothing to cancel in {self.state}")
        self._to("CANCELLED", "cancel")

    def request_write(self, command: ResolvedCommand) -> str:
        """Voice can only *request* a write; it never approves one."""
        if command.action != "write_request":
            return command.action
        return "WRITE_PENDING_APPROVAL: a human must approve the commit in the review dialog"