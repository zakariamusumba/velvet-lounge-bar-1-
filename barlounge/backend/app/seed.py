"""First-run data: menu (from your 17 photos), rooms, tables, stock, delivery areas, settings."""
from . import db, security

MENU = [
 # slug, name, category, station, price, image, description, stock item, per sale, featured
 ("beef-burger","Beef Burger","Grill & plates","kitchen",1250,"beef-burger.webp","Char-grilled beef patty, cheddar, pickles and house sauce on a toasted sesame bun. Served with chips.","Beef patties",1,1),
 ("chicken-wings","Chicken Wings","Grill & plates","kitchen",1100,"chicken-wings.webp","Sticky glazed wings finished on the grill, with a cooling dip.","Chicken wings (kg)",0.4,0),
 ("mixed-platter","Mixed Grill Platter","Grill & plates","kitchen",3800,"mixed-platter.webp","Skewers, nyama choma and flatbread with three dips. Built for a table of three to four.","Beef (kg)",0.9,1),
 ("chips-masala","Chips Masala","Grill & plates","kitchen",550,"chips-masala.webp","Crisp chips tossed in a spiced tomato masala.","Potatoes (kg)",0.35,0),
 ("samosas","Samosas","Grill & plates","kitchen",450,"samosas.webp","Four hand-folded samosas with spiced beef and kachumbari.","Samosa pastry (pcs)",4,0),
 ("mojito","Mojito","Cocktails","bar",850,"mojito.webp","White rum, fresh mint, lime and soda over crushed ice.","Rum 750ml",0.04,1),
 ("margarita","Margarita","Cocktails","bar",900,"margarita.webp","Tequila, lime and triple sec, served up with a salted rim.","Tequila 750ml",0.04,0),
 ("dawa-cocktail","Dawa Cocktail","Cocktails","bar",700,"dawa-cocktail.webp","Vodka, honey and lime muddled over ice. The Nairobi classic.","Vodka 750ml",0.04,0),
 ("hennessy-tot","Hennessy (tot)","Spirits","bar",450,"hennessy-tot.webp","A 30ml tot of Hennessy, neat, on the rocks or with a mixer.","Hennessy 750ml",0.04,0),
 ("hennessy-bottle","Hennessy VS (bottle)","Spirits","bar",14500,"hennessy-bottle.webp","Full 750ml bottle of Hennessy Very Special with mixers and ice.","Hennessy 750ml",1,1),
 ("johnnie-walker-black-tot","Johnnie Walker Black (tot)","Spirits","bar",400,"johnnie-walker-black-tot.webp","A 30ml tot of Johnnie Walker Black Label.","Johnnie Walker Black 750ml",0.04,0),
 ("johnnie-walker-black-bottle","Johnnie Walker Black Label (bottle)","Spirits","bar",9800,"johnnie-walker-black-bottle.webp","Full 750ml bottle of Johnnie Walker Black Label with mixers and ice.","Johnnie Walker Black 750ml",1,0),
 ("tusker","Tusker Lager","Beer & cider","bar",300,"tusker.webp","Kenya's own, served ice cold. 500ml.","Tusker 500ml",1,0),
 ("guinness","Guinness","Beer & cider","bar",350,"guinness.webp","Dark, smooth and properly chilled. 500ml.","Guinness 500ml",1,0),
 ("red-wine","Red Wine (bottle)","Wine","bar",3200,"red-wine.webp","A medium-bodied red from our cellar, served at room temperature.","Red wine 750ml",1,0),
 ("fresh-passion-juice","Fresh Passion Juice","Soft drinks","bar",350,"fresh-passion-juice.webp","Pressed passion fruit over ice, lightly sweetened.","Passion fruit (kg)",0.25,0),
 ("coca-cola","Coca-Cola","Soft drinks","bar",150,"coca-cola.webp","300ml bottle, served cold.","Coca-Cola 300ml",1,0),
]
# name, unit, category, opening qty, reorder level, cost per unit
STOCK = [
 ("Beef patties","pcs","Kitchen",60,15,180),("Chicken wings (kg)","kg","Kitchen",18,5,520),("Beef (kg)","kg","Kitchen",25,6,780),
 ("Potatoes (kg)","kg","Kitchen",40,10,90),("Samosa pastry (pcs)","pcs","Kitchen",200,40,12),("Passion fruit (kg)","kg","Kitchen",8,2,300),
 ("Rum 750ml","bottle","Bar",6,2,2400),("Tequila 750ml","bottle","Bar",4,2,3200),("Vodka 750ml","bottle","Bar",6,2,2100),
 ("Hennessy 750ml","bottle","Bar",5,2,9800),("Johnnie Walker Black 750ml","bottle","Bar",5,2,5600),
 ("Tusker 500ml","bottle","Bar",120,48,140),("Guinness 500ml","bottle","Bar",72,24,170),("Red wine 750ml","bottle","Bar",18,6,1500),
 ("Coca-Cola 300ml","bottle","Bar",96,36,45),
]
ROOMS = [
 ("Karen Classic","Regular","Garden-facing room with a king bed, rain shower and a writing desk.",2,9500,"tusker.webp","hero-bar.webp"),
 ("Executive Suite","Executive","Separate sitting area, walk-in wardrobe and a welcome bottle of red wine.",2,16500,"red-wine.webp","cellar-wine.webp"),
 ("VIP Terrace Suite","VIP","Private terrace over the gardens with a Johnnie Walker Black welcome pour.",3,24000,"johnnie-walker-black-bottle.webp","lounge-amber.webp"),
 ("VVIP Presidential","VVIP","Two bedrooms, a lounge and butler service. Arrives with a bottle of Hennessy VS.",4,48000,"hennessy-bottle.webp","pour-night.webp"),
]
TABLES = [("T1","Main bar",2,0),("T2","Main bar",2,0),("T3","Main bar",4,500),("T4","Main bar",4,500),
          ("TR1","Terrace Lounge",4,1000),("TR2","Terrace Lounge",6,1500),("TR3","Terrace Lounge",6,1500),
          ("V1","VIP booth",8,5000),("V2","VIP booth",10,7500),("G1","Garden",6,1000),("G2","Garden",8,1500)]
AREAS = [("Karen",300),("Langata",400),("Lavington",600),("Kilimani",700),("Westlands",800),("Ngong Road",500),("Nairobi CBD",900)]
SETTINGS = {"room_deposit_pct": "30", "order_deposit_pct": "30", "online_orders_open": "1"}


def run(app):
    with app.app_context():
        if db.one("SELECT COUNT(*) c FROM menu_items")["c"]:
            return
        with db.transaction():
            for k, v in SETTINGS.items():
                db.set_setting(k, v)
            for a, fee in AREAS:
                db.set_setting(f"area:{a}", fee)
            sup = db.run("INSERT INTO suppliers(name,contact,phone) VALUES('Karen Wholesale Beverages','Front desk','0700000000')")
            ids = {}
            for n, u, c, qty, rl, cost in STOCK:
                sid = db.run("INSERT INTO stock_items(name,unit,category,qty,reorder_level,last_cost,supplier_id) VALUES(?,?,?,?,?,?,?)", (n, u, c, qty, rl, cost, sup))
                db.run("INSERT INTO stock_batches(item_id,qty_in,qty_left,cost,ref,supplier_id) VALUES(?,?,?,?,'OPENING',?)", (sid, qty, qty, cost, sup))
                db.run("INSERT INTO stock_moves(item_id,kind,qty,ref) VALUES(?,'in',?,'OPENING')", (sid, qty))
                ids[n] = sid
            for i, (slug, name, cat, st, price, img, desc, sname, per, feat) in enumerate(MENU):
                db.run("INSERT INTO menu_items(slug,name,category,station,description,price,image,stock_item_id,stock_per_sale,featured,sort) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (slug, name, cat, st, desc, price, img, ids[sname], per, feat, i))
            for r in ROOMS:
                db.run("INSERT INTO rooms(name,tier,description,capacity,rate,amenity_image,backdrop) VALUES(?,?,?,?,?,?,?)", r)
            for t in TABLES:
                db.run("INSERT INTO tables_(label,zone,seats,deposit) VALUES(?,?,?,?)", t)


def ensure_admin(app):
    """Create the first administrator with a random password printed once to the console."""
    with app.app_context():
        if db.one("SELECT 1 FROM users WHERE role='admin'"):
            return None
        pw = security.temp_password()
        db.run("INSERT INTO users(email,name,role,pw_hash,must_change_pw) VALUES(?,?,?,?,1)",
               (app.config["ADMIN_EMAIL"].lower(), "Administrator", "admin", security.hash_pw(pw)))
        return app.config["ADMIN_EMAIL"].lower(), pw
