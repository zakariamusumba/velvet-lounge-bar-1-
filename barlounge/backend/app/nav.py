"""Sidebar links per role. A role only ever sees (and can only ever reach) its own panel."""
NAV = {
    "admin": [("admin.dashboard", "Overview"), ("admin.users", "Staff & access"), ("admin.audit", "Security log")],
    "manager": [("manager.dashboard", "Today"), ("manager.reports", "Sales reports"), ("manager.menu", "Menu & prices"),
                ("manager.spaces", "Rooms & tables"), ("manager.bookings", "Reservations"), ("manager.payments", "Payments & refunds"),
                ("manager.stock", "Stock overview"), ("manager.staff", "Staff & shifts"), ("manager.complaints", "Guest feedback"),
                ("manager.settings", "Business settings")],
    "reception": [("reception.dashboard", "Arrivals"), ("reception.book", "Book for a guest"), ("reception.order", "Phone & WhatsApp order"),
                  ("reception.pickups", "Pickups")],
    "waiter": [("waiter.tables", "Floor"), ("waiter.mine", "My orders")],
    "bartender": [("bar.board", "Bar queue")],
    "chef": [("kitchen.board", "Kitchen queue")],
    "cashier": [("cashier.dashboard", "To settle"), ("cashier.report", "Shift report")],
    "storekeeper": [("stockroom.levels", "Stock levels"), ("stockroom.sheet", "Daily sheet"), ("stockroom.receive", "Receive stock"),
                    ("stockroom.issue", "Issue / write off"), ("stockroom.count", "Closing count"), ("stockroom.expiry", "Expiry"),
                    ("stockroom.suppliers", "Suppliers"), ("stockroom.ledger", "Ledger")],
    "rider": [("delivery.jobs", "Deliveries")],
}
