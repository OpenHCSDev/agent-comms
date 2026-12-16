"""Transcript declarations own whether an existing streamed presentation may grow."""



class EventMerge:
    def merge(self, other):
        """Return a replacement event only when this declaration supports streaming."""
        return None


