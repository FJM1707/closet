"""Vocabulary for item details: colors, patterns, types, formality, warmth.

Outfit-building rules that use these live in rules.py.
"""

# key, label, representative sRGB (used for detection and swatches)
COLORS = [
    ("white", "White", (245, 245, 242)),
    ("cream", "Cream", (236, 226, 202)),
    ("beige", "Beige", (206, 186, 150)),
    ("brown", "Brown", (105, 72, 45)),
    ("black", "Black", (24, 24, 26)),
    ("charcoal", "Charcoal", (62, 63, 67)),
    ("grey", "Grey", (150, 150, 152)),
    ("navy", "Navy", (30, 40, 75)),
    ("denim", "Denim", (78, 104, 142)),
    ("blue", "Blue", (45, 95, 175)),
    ("light_blue", "Light blue", (150, 185, 222)),
    ("teal", "Teal", (20, 118, 120)),
    ("green", "Green", (45, 120, 62)),
    ("olive", "Olive", (108, 106, 52)),
    ("yellow", "Yellow", (232, 198, 52)),
    ("orange", "Orange", (228, 118, 42)),
    ("red", "Red", (188, 32, 38)),
    ("burgundy", "Burgundy", (108, 26, 42)),
    ("pink", "Pink", (234, 160, 182)),
    ("purple", "Purple", (108, 60, 140)),
]
COLOR_KEYS = {c[0] for c in COLORS}
COLOR_LABEL = {c[0]: c[1] for c in COLORS}

# key, label, bold?
PATTERNS = [
    ("solid", "Solid", False),
    ("subtle", "Subtle texture", False),
    ("stripes", "Stripes", True),
    ("checks", "Checks / plaid", True),
    ("floral", "Floral", True),
    ("dots", "Dots", True),
    ("graphic", "Graphic / print", True),
    ("animal", "Animal print", True),
]
PATTERN_KEYS = {p[0] for p in PATTERNS}
PATTERN_LABEL = {p[0]: p[1] for p in PATTERNS}

FORMALITY = [(1, "Lounge"), (2, "Casual"), (3, "Smart casual"), (4, "Business"), (5, "Formal")]
WARMTH = [(1, "Very light"), (2, "Light"), (3, "Medium"), (4, "Warm"), (5, "Very warm")]
FORMALITY_LABEL = dict(FORMALITY)
WARMTH_LABEL = dict(WARMTH)

# Where a piece can be worn in a layered outfit.
LAYERS = [("base", "Base"), ("mid", "Middle"), ("outer", "Outer")]
LAYERABLE = {"top", "dress", "mid", "outer"}
DEFAULT_LAYERS = {"top": {"base"}, "dress": {"base"}, "mid": {"mid"}, "outer": {"outer"}}

# Types per category, with default (formality, warmth) used as suggestions.
TYPES = {
    "top": [
        ("T-shirt", 2, 1), ("Long-sleeve T-shirt", 2, 2), ("Shirt", 3, 2), ("Blouse", 3, 1),
        ("Polo shirt", 2, 1), ("Tank top", 1, 1), ("Turtleneck", 3, 3),
    ],
    "bottom": [
        ("Jeans", 2, 3), ("Trousers", 4, 3), ("Chinos", 3, 2), ("Shorts", 2, 1),
        ("Skirt", 3, 2), ("Leggings", 1, 2), ("Joggers", 1, 3),
    ],
    "dress": [
        ("Casual dress", 2, 2), ("Shirt dress", 3, 2), ("Maxi dress", 3, 2),
        ("Evening dress", 5, 2), ("Jumpsuit", 3, 2),
    ],
    "mid": [
        ("Sweater", 3, 4), ("Cardigan", 3, 3), ("Hoodie", 1, 4), ("Sweatshirt", 1, 3),
        ("Vest", 4, 2), ("Fleece", 1, 4),
    ],
    "outer": [
        ("Jacket", 2, 3), ("Denim jacket", 2, 3), ("Leather jacket", 2, 3), ("Blazer", 4, 3),
        ("Coat", 4, 5), ("Puffer jacket", 2, 5), ("Raincoat", 2, 3),
    ],
    "shoes": [
        ("Sneakers", 2, 2), ("Boots", 3, 4), ("Dress shoes", 5, 2), ("Loafers", 4, 2),
        ("Sandals", 2, 1), ("Heels", 5, 1), ("Flats", 3, 1),
    ],
    "accessory": [
        ("Bag", 3, 0), ("Hat", 2, 3), ("Scarf", 3, 4), ("Belt", 3, 0),
        ("Sunglasses", 2, 0), ("Jewelry", 4, 0), ("Watch", 3, 0),
    ],
}
TYPE_NAMES = {cat: [t[0] for t in types] for cat, types in TYPES.items()}
TYPE_DEFAULTS = {t[0]: (t[1], t[2]) for types in TYPES.values() for t in types}

# Text prompts for the local CLIP classifier (averaged per type).
PROMPTS = (
    "a product photo of {}, clothing",
    "a photo of {} laid flat on a plain background",
)


def type_prompt_name(type_name):
    article = "" if type_name.endswith("s") or type_name in ("Jewelry",) else "a "
    return f"{article}{type_name.lower()}"
