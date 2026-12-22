"""Plain text to LaTeX."""

from __future__ import annotations

import re
import unicodedata

SPECIAL = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "%": r"\%", "&": r"\&", "#": r"\#", "_": r"\_", "$": r"\$",
           "~": r"\textasciitilde{}", "^": r"\textasciicircum{}", "<": r"\textless{}", ">": r"\textgreater{}", "|": r"\textbar{}",
           '"': "''", "“": "``", "”": "''", "‘": "`", "’": "'", "–": "--", "—": "---", "…": r"\ldots{}", "\u00a0": " ",
           "≤": r"$\leq$", "≥": r"$\geq$", "≈": r"$\approx$", "≠": r"$\neq$", "±": r"$\pm$", "×": r"$\times$", "·": r"$\cdot$",
           "→": r"$\rightarrow$", "−": "$-$", "∞": r"$\infty$", "√": r"$\surd$", "°": r"$^\circ$", "²": "$^2$", "³": "$^3$", "•": "-"}
GREEK = {"ALPHA", "BETA", "GAMMA", "DELTA", "EPSILON", "ZETA", "ETA", "THETA", "IOTA", "KAPPA", "LAMBDA", "MU", "NU", "XI",
         "PI", "RHO", "SIGMA", "TAU", "UPSILON", "PHI", "CHI", "PSI", "OMEGA"}
CAPITALS = {"GAMMA", "DELTA", "THETA", "LAMBDA", "XI", "PI", "SIGMA", "UPSILON", "PHI", "PSI", "OMEGA"}


def escape(text: str) -> str:
    """Plain text that LaTeX prints as it is, and can't run."""
    out = []
    for c in unicodedata.normalize("NFC", re.sub(r"\s+", " ", text)):
        if c in SPECIAL:
            out.append(SPECIAL[c])
        elif c.isascii():
            out.append(c if c.isprintable() else "")
        elif "\u00c0" <= c <= "\u017f":
            out.append(c)  # accented Latin letters, which every template can print
        elif (m := re.fullmatch(r"GREEK (SMALL|CAPITAL) LETTER ([A-Z]+)", unicodedata.name(c, "").replace("LAMDA", "LAMBDA"))) and (
                m[2] in (GREEK if m[1] == "SMALL" else CAPITALS)):
            out.append(rf"$\{m[2].lower() if m[1] == 'SMALL' else m[2].capitalize()}$")
        else:  # shortcut: other scripts lose letters LaTeX's default fonts lack; use XeLaTeX if papers need them
            out.append(unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode() or "?")
    return "".join(out)
