"""Voice command state machine for the desktop agent.

States: OFF -> ARMED -> LISTENING -> TRANSCRIBING -> INTERPRETING -> WORKING
-> REVIEW -> VERIFIED / FAILED / CANCELLED (see ``STATES``).

Safety rules encoded here (tested in tests/test_voice_command.py):
- the wake word only opens the microphone; it never executes anything;
- there is NO default wake phrase: the release chooses one (``wake_word``
  starts empty and activation is refused until it is configured);
- a wake trigger while the app is speaking, muted or locked is ignored;
- ambient audio is never uploaded: only a command captured after activation
  is sent, and pre-wake pre-roll is dropped if it cannot be separated;
- a partial transcript never launches work: only a finalized one resolves;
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

from sentinel.core.schemas import ContextSnapshot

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
    context: ContextSnapshot | None = None  # the context the command was resolved against


@dataclass
class VoiceSession:
    wake_word: str | None = None  # release choice; never a built-in default
    state: str = "ARMED"
    transcript: str = ""
    pending: ResolvedCommand | None = None
    last_result: str = ""
    muted: bool = False
    speaking: bool = False
    needs_repeat: bool = False
    reconciliation_required: bool = False
    history: list[tuple[str, str]] = field(default_factory=list)

    def _to(self, state: str, event: str) -> None:
        if state not in STATES:
            raise VoiceStateError(f"unknown state {state}")
        self.history.append((self.state, event))
        self.state = state

    # -- events ----------------------------------------------------------
    def configure_wake_phrase(self, name: str) -> None:
        """Set the release's wake phrase. A display-name change alone changes nothing else."""
        if not name or not name.strip():
            raise ValueError("wake phrase must be non-empty")
        self.wake_word = name.strip()

    def heard_wake_word(self, pre_roll_separable: bool = True) -> bool:
        """Wake word: open the mic, or interrupt speech and start over.

        Returns False (and does nothing) while muted or while the app is
        speaking, so its own playback cannot re-trigger it. ``pre_roll_separable``
        False means the pre-wake audio cannot be excluded; the pre-roll is
        dropped and the user is asked to repeat after the cue.
        """
        if self.wake_word is None:
            raise VoiceStateError("no wake phrase configured")
        if self.muted or self.speaking:
            return False
        if self.state == "ARMED":
            self._to("LISTENING", "wake")
        elif self.state in ("REVIEW", "VERIFIED", "FAILED", "CANCELLED"):
            self._to("LISTENING", "wake_again")
        elif self.state in ("LISTENING", "TRANSCRIBING", "INTERPRETING", "WORKING"):
            self._to("LISTENING", "wake_interrupt")
        else:
            return False
        self.transcript = ""
        self.pending = None
        self.needs_repeat = not pre_roll_separable
        return True

    def set_speaking(self, speaking: bool) -> None:
        """True while the app plays its own voice output."""
        self.speaking = speaking

    def mute(self) -> None:
        """Mic mute or workstation lock: capture stops and buffered audio is discarded."""
        self.muted = True
        self.transcript = ""
        self.pending = None
        self.needs_repeat = False
        if self.state in ("LISTENING", "TRANSCRIBING"):
            self._to("ARMED", "muted")

    def unmute(self) -> None:
        self.muted = False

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
        if self.state != "TRANSCRIBING":
            raise VoiceStateError(f"only a final transcript can resolve, not {self.state}")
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

    def verify(self, ok: bool | None, readback: dict | None = None) -> None:
        """A CVAT write is verified only by readback, never by the agent's claim.

        Pass the ``WriteResult`` as ``readback`` (or a dict with
        ``reconciled``/``reason``) so the state comes from the actual outcome.
        A bare ``verify(True)`` without readback evidence is refused: the UI
        cannot show VERIFIED on faith.
        """
        if self.state != "REVIEW":
            raise VoiceStateError(f"nothing to verify in {self.state}")
        if readback is not None:
            reconciled = bool(readback.get("reconciled", getattr(readback, "reconciled", False)))
            reason = readback.get("reason", getattr(readback, "reason", ""))
            if ok is not None and ok != reconciled:
                raise VoiceStateError("claimed outcome disagrees with readback evidence")
            if not reconciled and ("unknown" in reason or "unavailable" in reason
                                   or "unreconciled" in reason or "reconcile first" in reason):
                # Outcome uncertain: distinct from a plain mismatch, never shown as done.
                self.reconciliation_required = True
            ok = reconciled
        elif ok is True:
            raise VoiceStateError("verify(True) requires readback evidence")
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