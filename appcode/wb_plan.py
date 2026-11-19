"""WB-026 plan view: top-down XZ canvas rendering + hit-testing.

Pure draw/coordinate logic — ``wb.py`` owns the DOM events and the staging
scene. Transforms come from the service's ``resolved`` map (the builder's
own ``_placement_passes`` — spec D-1), so the plan can never drift from
what builds. Import identity: pytincture discovers sibling imports and
loads the app as ``appcode.wb``, so ``wb.py`` imports this module as
``appcode.wb_plan`` (guarded there — plan view degrades gracefully).
"""

from __future__ import annotations

import math

import js

PAD = 24  # canvas padding (px) around the room outline


class PlanView:
    """Renders the plan onto a canvas and converts canvas↔world coords."""

    def __init__(self, canvas_id: str = "wb-plan-canvas"):
        self._canvas_id = canvas_id
        self._scale = 1.0
        self._cx = 0.0  # world origin (x=0, z=0) in canvas px
        self._cz = 0.0

    # ---- coordinate transforms -------------------------------------------

    def x(self, wx: float) -> float:
        return self._cx + wx * self._scale

    def y(self, wz: float) -> float:
        return self._cz + wz * self._scale

    def to_world(self, px: float, py: float) -> tuple[float, float]:
        return (
            (px - self._cx) / self._scale,
            (py - self._cz) / self._scale,
        )

    def _tx(self, room_size, W: float, H: float) -> None:
        sx, _, sz = room_size
        self._scale = min((W - 2 * PAD) / sx, (H - 2 * PAD) / sz)
        self._cx, self._cz = W / 2, H / 2

    # ---- geometry ----------------------------------------------------------

    @staticmethod
    def _corners(entry: dict) -> list[tuple[float, float]]:
        """Rotated local corners (dx, dz) of the entry's XZ footprint."""
        yaw = entry["yaw"]
        hw, hd = entry["hw"], entry["hd"]
        cos, sin = math.cos(yaw), math.sin(yaw)
        return [
            (dx * cos - dz * sin, dx * sin + dz * cos)
            for dx, dz in ((hw, hd), (hw, -hd), (-hw, -hd), (-hw, hd))
        ]

    def hit_test(self, entries: list[dict], px: float, py: float) -> str | None:
        """Topmost entry whose yaw-aware rect contains the canvas point."""
        for entry in reversed(entries):
            wx, wz = self.to_world(px, py)
            dx, dz = wx - entry["x"], wz - entry["z"]
            cos, sin = math.cos(-entry["yaw"]), math.sin(-entry["yaw"])
            lx = dx * cos - dz * sin
            lz = dx * sin + dz * cos
            if abs(lx) <= entry["hw"] and abs(lz) <= entry["hd"]:
                return entry["id"]

    # ---- rendering ---------------------------------------------------------

    def render(self, room_size, entries, lights, spawn) -> None:
        canvas = js.document.getElementById(self._canvas_id)
        if canvas is None:
            return
        ctx = canvas.getContext("2d")
        W, H = canvas.width, canvas.height
        self._tx(room_size, W, H)
        sx, _, sz = room_size

        ctx.fillStyle = "rgba(127,127,127,0.08)"
        ctx.fillRect(0, 0, W, H)

        # faint 2 m grid
        ctx.strokeStyle = "rgba(127,127,127,0.12)"
        ctx.lineWidth = 1
        g = 2.0
        wx = -math.floor(sx / (2 * g)) * g
        while wx <= sx / 2:
            ctx.beginPath()
            ctx.moveTo(self.x(wx), self.y(-sz / 2))
            ctx.lineTo(self.x(wx), self.y(sz / 2))
            ctx.stroke()
            wx += g
        wz = -math.floor(sz / (2 * g)) * g
        while wz <= sz / 2:
            ctx.beginPath()
            ctx.moveTo(self.x(-sx / 2), self.y(wz))
            ctx.lineTo(self.x(sx / 2), self.y(wz))
            ctx.stroke()
            wz += g

        # room outline + wall labels (north = -z, screen top)
        ctx.strokeStyle = "#8a8ab0"
        ctx.lineWidth = 2
        ctx.strokeRect(
            self.x(-sx / 2), self.y(-sz / 2), sx * self._scale, sz * self._scale
        )
        ctx.fillStyle = "#8a8ab0"
        ctx.font = "11px sans-serif"
        ctx.textAlign = "center"
        ctx.fillText("N", W / 2, PAD - 8)
        ctx.fillText("S", W / 2, H - PAD + 14)
        ctx.textAlign = "left"
        ctx.fillText("W", PAD - 18, H / 2 + 4)
        ctx.textAlign = "right"
        ctx.fillText("E", W - PAD + 18, H / 2 + 4)

        # objects
        for entry in entries:
            pts = [
                (self.x(entry["x"] + dx), self.y(entry["z"] + dz))
                for dx, dz in self._corners(entry)
            ]
            ctx.beginPath()
            ctx.moveTo(pts[0][0], pts[0][1])
            for px, py in pts[1:]:
                ctx.lineTo(px, py)
            ctx.closePath()
            ctx.fillStyle = (
                "rgba(110,140,200,0.28)"
                if entry.get("collision_none")
                else "rgba(74,111,165,0.55)"
            )
            ctx.fill()
            ctx.strokeStyle = "#2b3550"
            ctx.lineWidth = 1
            ctx.stroke()
            if entry.get("warnings"):
                ctx.strokeStyle = "#e65555"  # R-A4 feasibility hint
                ctx.lineWidth = 2
                ctx.stroke()
            if entry.get("selected"):
                ctx.strokeStyle = "#ffd54f"
                ctx.lineWidth = 2
                ctx.stroke()
            if entry.get("ghost"):
                ctx.setLineDash([5, 4])
                ctx.strokeStyle = "#ffffff"
                ctx.lineWidth = 2
                ctx.stroke()
                ctx.setLineDash([])
            ctx.fillStyle = "#e8e8f0"
            ctx.font = "9px sans-serif"
            ctx.textAlign = "center"
            ctx.fillText(entry["id"], self.x(entry["x"]), self.y(entry["z"]) + 3)

        # lights
        for lt in lights or []:
            ctx.beginPath()
            ctx.arc(self.x(lt["x"]), self.y(lt["z"]), 5, 0, 2 * math.pi)
            ctx.fillStyle = lt.get("color") or "#ffddaa"
            ctx.globalAlpha = 0.8
            ctx.fill()
            ctx.globalAlpha = 1.0
            ctx.strokeStyle = "#2b3550"
            ctx.lineWidth = 1
            ctx.stroke()

        # player spawn marker + facing arrow
        if spawn:
            px, py = self.x(spawn["x"]), self.y(spawn["z"])
            ctx.beginPath()
            ctx.arc(px, py, 7, 0, 2 * math.pi)
            ctx.strokeStyle = "#3cb45a"
            ctx.lineWidth = 2
            ctx.stroke()
            f = math.radians(spawn.get("facing") or 0.0)
            dx, dy = math.sin(f), -math.cos(f)
            ctx.beginPath()
            ctx.moveTo(px, py)
            ctx.lineTo(px + dx * 16, py + dy * 16)
            ctx.stroke()

        return None
