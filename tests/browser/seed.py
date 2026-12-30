"""Seed a throwaway Closet data dir with synthetic clothes and a body photo."""
import io, json, os, secrets, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageChops
from werkzeug.security import generate_password_hash

S = Path(sys.argv[1]); (S / "inst").mkdir(parents=True, exist_ok=True)
(S / "inst/secrets.json").write_text(json.dumps({"SECRET_KEY": secrets.token_hex(16),
    "PASSWORD_HASH": generate_password_hash("test-password-123", method="scrypt")}))
os.environ.update(CLOSET_INSTANCE=str(S / "inst"), CLOSET_DATA=str(S / "data"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from closet import create_app, worker

BG = (240, 238, 232)
def mask_from_bg(img):
    diff = ImageChops.difference(img.convert("RGB"), Image.new("RGB", img.size, BG)).convert("L")
    rgba = img.convert("RGBA"); rgba.putalpha(diff.point(lambda v: 255 if v > 30 else 0)); return rgba

def shape(size, poly, color):
    im = Image.new("RGB", size, BG); ImageDraw.Draw(im).polygon(poly, fill=color)
    b = io.BytesIO(); im.save(b, "JPEG", quality=95); return b.getvalue()

tee = shape((1000, 900), [(300,100),(420,60),(580,60),(700,100),(950,300),(850,420),(740,330),(740,850),(260,850),(260,330),(150,420),(50,300)], (30,60,140))
tee2 = shape((1000, 900), [(300,100),(420,60),(580,60),(700,100),(950,300),(850,420),(740,330),(740,850),(260,850),(260,330),(150,420),(50,300)], (200,40,40))
pants = shape((700, 1400), [(150,50),(550,50),(620,1350),(400,1350),(350,400),(300,1350),(80,1350)], (60,60,60))
shoes = shape((1000, 500), [(80,250),(380,200),(460,400),(80,420)], (20,20,20))
dress = shape((900, 1500), [(330,50),(570,50),(650,500),(820,1450),(80,1450),(250,500)], (120,40,120))
person = Image.new("RGB", (900, 1800), BG); d = ImageDraw.Draw(person)
d.ellipse((370, 60, 530, 240), fill=(200,160,130))                       # head
d.polygon([(300,300),(600,300),(640,900),(260,900)], fill=(210,170,140))  # torso
d.polygon([(300,900),(440,900),(430,1650),(330,1650)], fill=(210,170,140))
d.polygon([(460,900),(600,900),(570,1650),(470,1650)], fill=(210,170,140))
d.polygon([(300,300),(240,320),(180,880),(230,890),(290,420)], fill=(210,170,140))
d.polygon([(600,300),(660,320),(720,880),(670,890),(610,420)], fill=(210,170,140))
pb = io.BytesIO(); person.save(pb, "JPEG", quality=95)

app = create_app({"WTF_CSRF_ENABLED": False})
c = app.test_client()
c.post("/login", data={"password": "test-password-123"})
for cat, data in [("top", tee), ("top", tee2), ("bottom", pants), ("shoes", shoes), ("dress", dress)]:
    c.post("/items/upload", data={"category": cat, "photos": [(io.BytesIO(data), "x.jpg")]}, content_type="multipart/form-data")
c.post("/me/upload", data={"photo": (io.BytesIO(pb.getvalue()), "me.jpg")}, content_type="multipart/form-data")
while worker.process_one(app.config["DB_PATH"], app.config["MEDIA_DIR"], mask_from_bg):
    pass
print("seeded")
