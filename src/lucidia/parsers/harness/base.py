from typing import Protocol

from ...contract.harness_contract import HarnessContract


#### [HarnessParser] ####
class HarnessParser(Protocol):
    client: str  # value of HarnessContract.client for every event it returns

    def parse(self, entry: dict, source: str) -> list[HarnessContract]:
        """Turn one entry of the client's log (already JSON-decoded) into events: none (entry ignored), one, or
        several (e.g. an assistant message holding three tool calls). `source` is the log file it was read from."""
        ...

    def texts(self, entry: dict) -> list[str | None]:
        """Readable text of each event parse() returns for this entry, in the same order (shown on demand)."""
        ...

    def targets(self, entry: dict) -> list[str | None]:
        """What each event parse() returns for this entry acts on, in the same order: the file a tool call reads or
        writes, the command it runs, the skill it loads... None for an event without such a target."""
        ...

    def inputs(self, entry: dict) -> list[dict | None]:
        """What the client built each event from, in the same order: the fields it logged with an injection or a
        record (a snapshot of the environment, the model's identity, the flags of a mode...). None when it logged
        nothing beyond the text."""
        ...

    # Optional: the interface the session of this entry was reached from, as the harness names it ("cli", "desktop"...),
    # when the entry says; None otherwise. Its knowledge "interfaces" gives the names the pages show
    # (clients.session_interfaces).
    # def interface(self, entry: dict) -> str | None: ...

    # Optional: other facts of the session this entry says, when it says them: {"workdir": the folder it runs in
    # ($HOME -> ~), "version": the harness's release}; {} otherwise. The first
    # entries of a session are read for them (clients.session_facts), the first value of each wins.
    # def facts(self, entry: dict) -> dict: ...

    # Optional: who started the turn this entry opens, "person" (typed) or "program" (a hook, a script or another
    # program driving the harness); None when the entry is not a turn, or says nothing of its origin. A session is a
    # program's when at least one turn is and none is a person's (clients.session_starters).
    # def started_by(self, entry: dict) -> str | None: ...
