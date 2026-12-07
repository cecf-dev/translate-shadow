"""Canonical volume metadata shared by the scraper, translator and site builder."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VolumeDef:
    """A single novel volume with its chapter range and display names."""

    id: str
    name: str
    name_es: str
    start: int
    end: int

    @property
    def label(self) -> str:
        """Short label used in the interactive CLI reference (e.g. ``Vol. 1: ...``)."""
        return self.name.replace("Volume ", "Vol. ", 1)


VOLUME_DEFS: tuple[VolumeDef, ...] = (
    VolumeDef("vol-1", "Volume 1: Child of Shadows", "Volumen 1: Hijo de las Sombras", 1, 95),
    VolumeDef("vol-2", "Volume 2: Demon of Change", "Volumen 2: Demonio del Cambio", 96, 350),
    VolumeDef("vol-3", "Volume 3: Prince of Nothing", "Volumen 3: Príncipe de la Nada", 351, 600),
    VolumeDef("vol-4", "Volume 4: Chain Breaker", "Volumen 4: Rompe Cadenas", 601, 750),
    VolumeDef("vol-5", "Volume 5: Dread Night", "Volumen 5: Noche del Terror", 751, 1060),
    VolumeDef(
        "vol-6",
        "Volume 6: All the Devils Are Here",
        "Volumen 6: Todos los Demonios Están Aquí",
        1061,
        1230,
    ),
    VolumeDef("vol-7", "Volume 7: The Tomb of Ariel", "Volumen 7: La Tumba de Ariel", 1231, 1590),
    VolumeDef("vol-8", "Volume 8: Lord of Shadows", "Volumen 8: Señor de las Sombras", 1591, 1840),
    VolumeDef("vol-9", "Volume 9: Throne of War", "Volumen 9: Trono de Guerra", 1841, 2260),
    VolumeDef(
        "vol-10",
        "Volume 10: Dark Lord's Travelogue",
        "Volumen 10: Bitácora del Señor Oscuro",
        2261,
        2720,
    ),
    VolumeDef(
        "vol-11",
        "Volume 11: The Song of Ariadne",
        "Volumen 11: La Canción de Ariadne",
        2721,
        3000,
    ),
    VolumeDef(
        "vol-12",
        "Volume 12: Prelude to Apocalypse",
        "Volumen 12: Preludio del Apocalipsis",
        3001,
        3160,
    ),
)

# Reference guide shown in interactive mode: (label, start, end).
REFERENCE_VOLUMES = [(volume.label, volume.start, volume.end) for volume in VOLUME_DEFS]

# Labels for synthesized volumes (chapter 0 and chapters beyond the last known volume).
VOL0_LABEL = ("vol-0", "Volume 0: Auxiliary", "Volumen 0: Auxiliar")
EXTRA_LABEL = ("vol-extra", "Volume 13 (ongoing)", "Volumen 13 (en curso)")
