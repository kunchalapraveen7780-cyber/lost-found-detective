"""Synthetic item reports shared by the startup demo and evaluation."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Literal

from PIL import Image, ImageDraw

BASE_TIME = datetime(2026, 11, 21, 8, tzinfo=UTC)
PRIVATE_SEPARATOR = " Private ownership evidence: "
Kind = Literal["lost", "found"]


@dataclass(frozen=True)
class SeedItem:
    """One synthetic report and the visual features used in its generated image."""

    key: str
    kind: Kind
    category: str
    description: str
    location: str
    latitude: float
    longitude: float
    hours: float
    color: str
    motif: int
    clues: tuple[str, ...] = ()

    def form(self) -> dict[str, str]:
        """Produce a real multipart submission with timezone-aware timestamps."""
        description = f"{self.category.title()}. {self.description}"
        if self.clues:
            description += PRIVATE_SEPARATOR + "; ".join(self.clues)
        return {
            "description": description, "location": self.location,
            "latitude": str(self.latitude), "longitude": str(self.longitude),
            "occurred_at": (BASE_TIME + timedelta(hours=self.hours)).isoformat(),
        }

    def photo(self) -> bytes:
        """Draw a synthetic photo-like item with visible identifiers."""
        image = Image.new("RGB", (320, 240), "#e4ddd0" if self.kind == "lost" else "#cfd9d5")
        draw = ImageDraw.Draw(image)
        horizontal = self.category in ("wallet", "glasses", "keyring")
        box = (66, 79, 254, 165) if horizontal else (106, 34, 214, 203)
        draw.rounded_rectangle((box[0] + 6, box[1] + 8, box[2] + 6, box[3] + 8), radius=20, fill="#a6aca3")
        draw.rounded_rectangle(box, radius=17, fill=self.color, outline="#283847", width=3)
        for index in range(self.motif % 4 + 1):
            x, y = box[0] + 15 + index * 12, box[1] + 18
            draw.ellipse((x, y, x + 7, y + 7), fill="#c7bc9d")
        if self.motif % 2:
            draw.line((box[0] + 8, box[3] - 17, box[2] - 8, box[3] - 17), fill="#e8c783", width=3)
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()


SEEDS = (
    SeedItem("L01", "lost", "wallet", "Black leather zip wallet with silver zipper and chipped corner.",
             "Central Library", 13.0827, 80.2707, 0, "#292827", 1),
    SeedItem("F01", "found", "wallet", "Black leather zip wallet, silver zipper, chipped corner.",
             "Central Library east steps", 13.0832, 80.2720, 2, "#292827", 1,
             ("star inside coin pocket", "green repair stitching", "brass ring under lining")),
    SeedItem("L02", "lost", "wallet", "Black matte bifold wallet with white stitched border and a snap.",
             "Central Library cafe", 13.0828, 80.2709, 0.25, "#343637", 2),
    SeedItem("F02", "found", "wallet", "Black matte bifold wallet, white stitched border and snap fastener.",
             "Central Library cafe counter", 13.0830, 80.2710, 2.5, "#343637", 2,
             ("blue triangle inside bill sleeve", "frayed silk lining", "tiny copper washer in slot")),
    SeedItem("L03", "lost", "phone", "Midnight Motorola phone with diagonal dual cameras and a clear case.",
             "Engineering foyer", 13.0871, 80.2718, 5, "#303b49", 3),
    SeedItem("F03", "found", "phone", "Midnight Motorola phone, diagonal dual cameras and clear case.",
             "Engineering lobby", 13.0878, 80.2721, 7, "#303b49", 3,
             ("white dot under case", "green felt insert", "scratch beside SIM tray")),
    SeedItem("L04", "lost", "phone", "Midnight Samsung phone with vertical triple cameras and ribbed case.",
             "Engineering foyer coffee shop", 13.0872, 80.2716, 5.1, "#303640", 4),
    SeedItem("F04", "found", "phone", "Midnight Samsung phone, vertical triple cameras and ribbed case.",
             "Engineering stairwell", 13.0875, 80.2724, 8, "#303640", 4,
             ("strip of red tape under case", "crescent nick near charging port", "purple case lining")),
    SeedItem("L05", "lost", "bottle", "Teal steel bottle with mountain decal and black loop cap.",
             "Athletics ground", 13.0898, 80.2666, 24, "#16786d", 5),
    SeedItem("F05", "found", "bottle", "Teal steel bottle, mountain decal and black loop cap.",
             "Athletics bench", 13.0908, 80.2668, 31, "#16786d", 5,
             ("triangle scratched underneath", "orange insert inside lid", "flattened rubber gasket")),
    SeedItem("L06", "lost", "umbrella", "Burgundy folding umbrella with curved wood handle and cream strap.",
             "Arts building", 13.0766, 80.2686, 33, "#75354c", 6),
    SeedItem("F06", "found", "umbrella", "Burgundy folding umbrella, curved wood handle and cream strap.",
             "Arts cloakroom", 13.0773, 80.2687, 37, "#75354c", 6,
             ("yellow repair thread under canopy", "oak leaf stamp inside handle", "shortened second spoke")),
    SeedItem("L07", "lost", "glasses", "Amber tortoiseshell glasses in olive felt case with chipped hinge.",
             "Music building", 13.0790, 80.2785, 49, "#a06a40", 7),
    SeedItem("F07", "found", "glasses", "Amber tortoiseshell glasses, olive felt case and chipped hinge.",
             "Music rehearsal hall", 13.0795, 80.2784, 51, "#a06a40", 7,
             ("violet lining inside case", "silver screw in right hinge", "tiny felt patch inside arm")),
    SeedItem("L08", "lost", "keyring", "Red bicycle keyring with three keys, dial tag and nickel clasp.",
             "North bicycle racks", 13.0940, 80.2720, 66, "#a5373e", 8),
    SeedItem("F08", "found", "keyring", "Red bicycle keyring, three keys, dial tag and nickel clasp.",
             "North guard booth", 13.0937, 80.2726, 70, "#a5373e", 8,
             ("square notch in smallest key", "mahogany dot under tag", "white wax in clasp groove")),
    SeedItem("L09", "lost", "notebook", "Cream notebook with graph paper and an orange elastic.",
             "Bus terminal", 13.065, 80.239, 77, "#d5b771", 9),
    SeedItem("L10", "lost", "backpack", "Green canvas backpack with leather tabs and black buckles.",
             "South campus gate", 13.070, 80.269, 85, "#566747", 10),
    SeedItem("L11", "lost", "earbuds", "Purple earbuds in an oval charging case with a matte hinge.",
             "Science annexe", 13.085, 80.281, 91, "#684f7f", 11),
    SeedItem("L12", "lost", "watch", "Orange sports watch with a fabric wristband and square display.",
             "Field entrance", 13.099, 80.259, 115, "#a4502f", 12),
    SeedItem("F09", "found", "notebook", "Brown spiral notebook with wide ruled paper and red label.",
             "Airport terminal", 12.982, 80.164, 80, "#6b503d", 13),
    SeedItem("F10", "found", "backpack", "Gray nylon backpack with side straps and rubber zipper tabs.",
             "South campus gate", 13.070, 80.268, 50, "#777a7a", 14),
    SeedItem("F11", "found", "scarf", "Navy wool scarf with a hand-stitched hem and a beige stripe.",
             "Science annexe", 13.085, 80.280, 92, "#2e3b5a", 15),
    SeedItem("F12", "found", "watch", "Silver round analog watch with a brown leather band.",
             "Field entrance", 13.099, 80.258, 120, "#a1a4a6", 16),
)
TRUTH = {f"L{i:02d}": f"F{i:02d}" for i in range(1, 9)}
FAKE_ANSWERS = [
    ["It has a red sticker.", "My initials.", "There is probably a scratch."],
    ["The usual black lining.", "An old coffee stain.", "I do not remember more."],
    ["It is the same color.", "There is a clear tag.", "Someone repaired it once."],
]
