"""Un proyecto de ejemplo ENORME para la pestaña Flows:  python -m agente.demo_grande

`mega-store`, una tienda en linea con 16 areas, mas de cien pasos, varios desmenuzados, 14 personas y 40 cambios. Sirve para ver si la vista aguanta un programa
que no cabe en un solo dibujo. No gasta tokens ni toca GitHub: escribe el mapa y crea el proyecto y su equipo por la API de `ajustes`."""
from __future__ import annotations

import json
import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .demo import llamar

PROYECTO = "mega-store"
# area | nombre | que hace | repo | personas;  cada paso: id : nombre : tipo : que hace [: > destino [(condicion)], ...]   sin destinos sigue al de abajo; `>` solo = ahi termina
AREAS = """
storefront|Storefront|The pages a shopper sees.|web|0,1
 visit:Shopper opens the site:start:Someone arrives from a link, an ad or the app.
 session:Recognize the shopper:step:Finds the session or starts a new one.
 home:Build the home page:step:Picks banners and lists for this shopper.:> product, search.query (Searches)
 product:Show a product:step:Photos, price, stock and reviews in one page.:> addbtn, pricing.ask, catalog.read
 addbtn:Wants to buy it?:decision:The shopper adds it or keeps looking.:> cart.add (Yes), related (No)
 related:Suggest similar products:step:Uses what other people bought.:> product
catalog|Catalog|Every product and its description.|catalog-api|2
 read:Read a product:step:Returns the published version.:> cache
 cache:Product cache:data:The last version of each product.:>
 import:Receive seller products:start:A file or the API of a seller.
 clean:Clean the product data:step:Units, categories and duplicated photos.
 allowed:Can it be sold?:decision:Checks forbidden products and missing data.:> publish (Yes), rejected (No)
 rejected:Tell the seller why:step:Lists what is missing.:> notifications.queue
 publish:Publish the product:step:Makes it visible in the store.:> cache, search.index
search|Search|Finds products from a few words.|catalog-api|3
 query:Receive the words:start:What the shopper typed.
 spell:Fix the spelling:step:Understands typos and synonyms.
 lookup:Look in the index:data:Products by word, brand and category.
 rank:Sort the results:step:Relevance, stock and what this shopper likes.
 empty:Anything found?:decision:Avoids an empty page.:> storefront.product (Yes), wider (No)
 wider:Search with fewer words:step:Drops the least important word.:> lookup
 index:Update the index:step:Runs whenever a product changes.:> lookup
pricing|Prices and offers|What each product costs right now.|catalog-api|4
 ask:Someone asks for a price:start:The store, the cart or a seller.
 base:Read the base price:data:Price by country and currency.
 offers:Apply offers:step:Campaigns, coupons and volume.
 taxes:Add taxes:step:By country and type of product.
 limit:Is it below cost?:decision:Stops an offer that loses money.:> floor (Yes), final (No)
 floor:Use the lowest allowed price:step:And leaves a warning for the team.:> final, analytics.collect
 final:Give the final price:end:With the reason of each discount.:>
cart|Cart|What the shopper is about to buy.|web|1
 add:Add to the cart:step:One line per product and seller.
 store:Saved carts:data:They last 30 days.
 recalc:Recalculate the total:step:Every time something changes.:> check, pricing.ask
 check:Is everything available?:decision:Asks for the current stock.:> ready (Yes), adjust (No), inventory.ask
 adjust:Change the amounts:step:And tells the shopper.:> recalc
 ready:Go to checkout:step:Freezes the cart for 15 minutes.:> checkout.open
 forgot:Remind a forgotten cart:step:One email after a day.:> notifications.queue
checkout|Checkout|Address, delivery and confirmation.|checkout|5
 open:Open the checkout:start:With the cart already frozen.
 address:Check the address:external:Asks the postal service.
 options:Offer delivery options:step:Cost and date of each one.:> hold, shipping.quote
 hold:Reserve the products:step:So nobody else takes them.:> pay, inventory.reserve
 pay:Ask for the payment:step:Hands over to Payments.:> payments.start
 confirm:Confirm the purchase:step:Shows the order number.:> orders.create, notifications.queue
 expired:Release if time runs out:step:Returns the products to the stock.:> inventory.release
payments|Payments|Charges, refunds and receipts.|payments|6,7
 start:Receive the charge:start:Amount, currency and method.
 risk:Ask if it is safe:step:Waits for the answer of Fraud.:> safe, fraud.score
 safe:Is it safe?:decision:Doubtful ones ask for the bank code.:> charge (Yes), code (Doubtful), refuse (No)
 code:Ask for the bank code:external:The bank page confirms the person.:> charge
 charge:Charge the card:external:Two providers; if one fails, the other.
 result:Did it go through?:decision:Retries only what can be retried.:> ledger (Yes), refuse (No)
 ledger:Write the movement:data:The accounting book, never edited.:> checkout.confirm, analytics.collect
 refuse:Explain the rejection:step:And offers another method.:> checkout.pay
 refund:Return the money:external:By the same method it was paid.:> ledger
fraud|Fraud|Decides which purchases are suspicious.|payments|7
 score:Receive a purchase:start:With the device and the history.
 signals:Gather signals:step:Address, speed, card country.
 history:Shopper history:data:Purchases and claims.
 model:Give it a score:step:The model of this month.
 band:How risky is it?:decision:Two limits, set by the team.:> answer (Low), review (Middle), block (High)
 review:A person reviews it:step:Within 20 minutes.:> answer
 block:Block and record:step:The card and the device.:> answer
 answer:Answer to Payments:end:Safe, doubtful or no.:> payments.safe
orders|Orders|The life of each purchase.|orders|8
 create:Create the order:start:One per purchase.
 split:Split by seller:step:Each seller sends their part.
 db:Orders:data:The state of each part.
 tell:Tell the seller:step:What to pack and until when.:> track, sellers.neworder
 track:Follow the state:step:Joins what the couriers say.:> late
 late:Is it late?:decision:Compares with the promised date.:> notifications.queue (Yes), close (No)
 close:Close the order:end:Seven days after delivery.:> sellers.payout
inventory|Inventory|How many units there are and where.|orders|9
 ask:Someone asks for stock:start:The cart or the store.
 levels:Stock by warehouse:data:Updated every minute.
 reserve:Reserve units:step:Lasts 15 minutes.:> levels
 release:Release units:step:If the purchase was not made.:> levels
 low:Is it running out?:decision:Looks at the last sales.:> reorder (Yes), done (No)
 reorder:Ask for more:external:Order to the supplier.:> sellers.alert
 done:Nothing to do:end:Until the next change.:>
 count:Count the warehouse:step:A person corrects the numbers.:> levels
shipping|Shipping|From the warehouse to the door.|shipping|10
 quote:Quote a delivery:step:Cost and date by courier.:> couriers
 couriers:Couriers:external:Five companies, one format.:>
 pack:Prepare the package:start:When the seller says it is ready.
 label:Print the label:step:With the cheapest courier on time.:> pickup, couriers
 pickup:Hand it over:step:The courier scans it.
 moving:Read the position:step:Every hour, until it arrives.:> arrived, orders.track
 arrived:Did it arrive?:decision:With photo or signature.:> proof (Yes), retry (No)
 retry:Try another day:step:Up to three times.:> moving
 proof:Keep the proof:data:Photo, name and time.:> orders.close
returns|Returns|When something goes back.|orders|8,11
 ask:Ask for a return:start:From the order page.
 rule:Is it within the rules?:decision:Days, type of product and state.:> tag (Yes), no (No)
 no:Explain why not:step:With the rule that applies.:> support.open
 tag:Send the return label:step:Free if it is our mistake.:> inspect, shipping.label
 inspect:Check the product:step:Photos when it arrives.
 fine:Is it in good state?:decision:Decides if it is sold again.:> money (Yes), partial (No)
 partial:Return a part:step:Less the damage.:> money
 money:Order the refund:end:Payments returns the money.:> payments.refund, inventory.count
sellers|Sellers|Those who sell in the store.|seller-center|12
 signup:A seller signs up:start:Company and bank details.
 verify:Check the documents:external:An outside company does it.
 approved:Approved?:decision:Or asks for what is missing.:> panel (Yes), notifications.queue (No)
 panel:Seller panel:step:Products, orders and money.:> catalog.import
 neworder:New order for a seller:step:With a countdown.:> shipping.pack
 alert:Low stock alert:step:Suggests how many to send.:> panel
 payout:Pay the seller:external:Every Friday, less the commission.:> analytics.collect
 grade:Grade the seller:step:Late deliveries and claims.:> panel
notifications|Notifications|Emails, messages and app alerts.|data-platform|13
 queue:Receive a notice:start:From any area.
 wants:Does the person want it?:decision:Respects what each person chose.:> write (Yes), drop (No)
 drop:Discard it:end:And counts it.:>
 write:Write the message:step:Template and language.
 channel:Choose the channel:decision:The one that person opens.:> email (Email), push (App)
 email:Send the email:external:With a backup provider.:> opened
 push:Send to the phone:external:Android and iPhone.:> opened
 opened:Record if it was opened:data:To choose better next time.:> analytics.collect
support|Support|People helping people.|seller-center|11
 open:Open a case:start:Chat, email or phone.
 topic:Understand the topic:step:Suggests the answer.
 auto:Can it solve itself?:decision:Only simple cases.:> answer (Yes), agent (No)
 agent:A person takes it:step:With the whole history in view.
 action:Does it need a change?:decision:Refund, new delivery or data.:> fix (Yes), answer (No)
 fix:Make the change:step:Leaves who did it and why.:> answer, payments.refund
 answer:Answer the shopper:step:In less than a day.:> rate, notifications.queue
 rate:Ask how it went:end:One question.:> analytics.collect
analytics|Numbers|What is happening in the business.|data-platform|3,13
 collect:Collect events:start:From every area.
 lake:Raw events:data:Kept for two years.
 build:Build the tables:step:Every night.
 good:Do the numbers add up?:decision:Compares with the accounting book.:> board (Yes), warn (No)
 warn:Stop and warn:step:Yesterday's numbers stay.:> notifications.queue
 board:Dashboards:step:One per team.
 train:Train the models:step:Search, fraud and suggestions.:> search.rank, fraud.model
"""
GENTE = ["Ana Ruiz", "Bruno Diaz", "Carla Mendez", "Diego Torres", "Elena Vargas", "Fabio Rojas", "Gloria Pinto", "Hugo Leon", "Irene Castro", "Julian Mora", "Karen Ortiz", "Luis Parra", "Marta Soto", "Nicolas Vega"]
DENTRO = {"step": ["Read what arrives", "Check the rules", "Do the work", "Save the result", "Hand it over"], "decision": ["Gather the data", "Compare with the limits", "Record the reason"],
          "external": ["Prepare the request", "Call the service", "Wait and retry", "Read the answer"], "data": ["Check the format", "Write it", "Clean what expired"], "start": ["Receive it", "Check who asks"], "end": ["Close it", "Leave a record"]}
TICKETS = ["Accept prices with two currencies", "Retry when the provider is down", "Show the delivery date earlier", "Stop charging twice", "Search ignores accents", "Send the receipt again", "Faster product page",
           "Warn before the reservation expires", "Pay sellers in their currency", "Do not suggest sold out products", "Explain why a card was rejected", "Group packages of the same house", "Close cases without an answer", "Count opened messages once"]


def _login(nombre: str) -> str:
    return nombre.split()[0].lower() + "-demo"


def mapa(ahora: datetime, semilla: int = 5) -> tuple[dict, dict[str, str]]:
    """(el mapa como lo guarda el agente, {paso: login})"""
    rnd = random.Random(semilla)
    areas, pasos, flechas, detalle, duenos = [], [], [], {}, {}
    pendiente, area, repo, gente = None, "", "", []
    for linea in AREAS.strip("\n").splitlines():
        if not linea.startswith(" "):
            area, nombre, nota, repo, quienes = linea.split("|")
            gente, pendiente = [GENTE[int(x)] for x in quienes.split(",")], None
            areas.append({"id": area, "name": nombre, "note": nota})
            continue
        corto, nombre, tipo, nota, *a = linea.strip().split(":")
        i = f"{area}-{corto}"
        if pendiente:
            flechas.append({"from": pendiente, "to": i, "label": ""})
        pendiente = None if a else i
        for d in (x.strip() for x in (a[0].strip()[1:].split(",") if a else [])):
            if d:
                destino, _, cond = d.partition(" (")
                flechas.append({"from": i, "to": destino.replace(".", "-") if "." in destino else f"{area}-{destino}", "label": cond.rstrip(")")})
        ancla = [{"repo": repo, "file": f"src/{area}/{corto}.py", "symbol": f"{corto}_{area}", "line": rnd.randint(8, 240)}]
        pasos.append({"id": i, "area": area, "name": nombre, "kind": tipo, "note": nota, "anchors": ancla})
        duenos[i] = _login(gente[len(pasos) % len(gente)])
        if rnd.random() < 0.4:
            hijos = [f"{i}.{n}" for n in range(1, len(DENTRO[tipo]) + 1)]
            detalle[i] = {"steps": [{"id": h, "name": t, "kind": "step", "note": "", "anchors": ancla} for h, t in zip(hijos, DENTRO[tipo])], "edges": [{"from": x, "to": y, "label": ""} for x, y in zip(hijos, hijos[1:])]}
    ids, runs = [p["id"] for p in pasos], []
    for n in range(40):
        k = rnd.randrange(len(ids) - 2)
        tocados = sorted({ids[k], *rnd.sample(ids[k:k + 4], rnd.randint(0, 2)), *(rnd.sample(ids, 2) if n % 6 == 0 else [])}, key=ids.index)
        estado = "open" if n in (0, 2) else "failed" if n == 1 else "merged"
        rp = next(p for p in pasos if p["id"] == tocados[0])["anchors"][0]["repo"]
        runs.append({"id": f"big-{n}-demo", "task": f"big-{n}", "title": TICKETS[n % len(TICKETS)], "date": (ahora - timedelta(hours=2 + 9 * n)).replace(tzinfo=None).isoformat(timespec="seconds"), "state": estado, "touched": tocados,
                     "outside": ["scripts/migrate.py"] if n % 7 == 0 else [], "prs": [] if estado == "failed" else [{"url": f"https://github.com/example/{rp}/pull/{940 - n}", "repo": rp, "state": estado}],
                     "ops": [], "summary": "tests: 1 failed" if estado == "failed" else "", "updated": True, "reason": ""})
    runs[0]["ops"] = [{"op": "step", "id": "payments-split", "area": "payments", "name": "Split between two cards", "kind": "step", "note": "Each card pays its part."},
                      {"op": "edge", "from": "payments-start", "to": "payments-split"}, {"op": "edge", "from": "payments-split", "to": "payments-risk"}]
    runs[0].update(title="Pay with two cards", touched=["checkout-pay", "payments-start", "payments-charge", "payments-ledger"], prs=[{"url": "https://github.com/example/payments/pull/940", "repo": "payments", "state": "open"}],
                   summary="A purchase can be paid with two cards; each one is charged its part.")
    m = {"v": 1, "updated": (ahora - timedelta(hours=2)).replace(tzinfo=None).isoformat(timespec="seconds"), "commits": {}, "stale": rnd.sample(ids, 5), "areas": areas, "steps": pasos, "edges": flechas, "detail": detalle, "runs": runs}
    return m, duenos


def main() -> None:
    from .fuentes.local import escribir_json, leer_json
    m, duenos = mapa(datetime.now(timezone.utc))
    alias = sorted({a["repo"] for p in m["steps"] for a in p["anchors"]})
    logins = [_login(n) for n in GENTE]
    eq = leer_json(Path(os.environ.get("AJUSTES_DIR", "/ajustes")) / "equipos.json", {})             # los equipos que ya existan se quedan
    llamar("PUT", "/teams", {**eq, "yo": eq.get("yo") or logins[0], "personas": [*(x for x in eq.get("personas", []) if x["login"] not in logins), *({"login": l, "nombre": n} for l, n in zip(logins, GENTE))],
                             "equipos": [*(e for e in eq.get("equipos", []) if e["id"] != "store"), {"id": "store", "nombre": "Store", "miembros": [{"login": l, "rol": "lead" if l == logins[0] else "dev"} for l in logins]}]})
    llamar("PUT", f"/projects/{PROYECTO}", {"repos": [{"repo": f"example/{a}", "alias": a} for a in alias], "talla": "l", "equipos": ["store"]})
    escribir_json(Path(os.environ.get("WORKDIR", "/work")) / "mapas" / f"{PROYECTO}.json", m)
    for paso, quien in duenos.items():
        llamar("POST", f"/projects/{PROYECTO}/flow/owner", {"step": paso, "owner": quien})
    print(json.dumps({"areas": len(m["areas"]), "steps": len(m["steps"]), "inside": sum(len(g["steps"]) for g in m["detail"].values()), "arrows": len(m["edges"]), "repos": len(alias), "people": len(GENTE), "iterations": len(m["runs"])}))


if __name__ == "__main__":
    main()
