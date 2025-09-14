from .models import Bridge

class BridgeManager:
    def __init__(self):
        # active bridges stored by ID
        self.bridges: dict[int, Bridge] = {}

    def load_from_db(self, db):
        """Load all active bridges from the DB at startup"""
        self.bridges.clear()
        for bridge in db.query(Bridge).filter_by(active=True).all():
            self.bridges[bridge.id] = bridge
        print(f"[Manager] Loaded {len(self.bridges)} active bridges")

    async def add(self, bridge: Bridge):
        """Add a bridge safely (no duplicates)"""
        if bridge.id in self.bridges:
            print(f"[Manager] ⚠️ Bridge {bridge.id} already active, skipping")
            return
        self.bridges[bridge.id] = bridge
        print(f"[Manager] ✅ Bridge {bridge.id} added")

    async def remove(self, bridge_id: int):
        """Remove a bridge cleanly"""
        if bridge_id in self.bridges:
            del self.bridges[bridge_id]
            print(f"[Manager] ✅ Bridge {bridge_id} removed")
manager = BridgeManager()

