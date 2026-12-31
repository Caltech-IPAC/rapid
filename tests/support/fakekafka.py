"""A kafka-python admin client's three calls on a set of topic names, for the tests of a label's own topic."""

from __future__ import annotations


class Admin:
    """Lists its topics, records each request to make one, and makes it unless asked only to validate;
    ``refusing``, an exception, is raised by a request in place of its answer."""

    def __init__(self, *topics: str):
        self.topics, self.asked, self.closed, self.refusing = set(topics), [], 0, None

    def list_topics(self) -> list[str]:
        return sorted(self.topics)

    def create_topics(self, new_topics, validate_only=False) -> None:
        self.asked += [(t.name, t.num_partitions, t.replication_factor, t.topic_configs, validate_only) for t in new_topics]
        if self.refusing is not None:
            raise self.refusing
        if not validate_only:
            self.topics |= {t.name for t in new_topics}

    def close(self) -> None:
        self.closed += 1
