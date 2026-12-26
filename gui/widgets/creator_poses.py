"""
The Creator window's pose list: filling it, playing the picked pose (its props load on a worker), the owl's landing
preview, the Leisure idle switch and an outfit's change pose (Cautious Camouflage's hood). A mixin of
FaceMakeupDialog; what a pose shows is worked out in CharacterParts.
"""

from __future__ import annotations

import threading

from PySide6 import QtCore

from core.caches import cache_of
from gui.widgets.face_makeup_data import OWL_POSE
from gui.widgets.face_makeup_widgets import ICON_ROLE, RARITY_ROLE, TRAIT_ROLE, TAGS_ROLE, LOCAL_ROLE
from gui.widgets.face_makeup_workers import _load_pose_worker


LEISURE_SETTING = "creator.leisure_idle"  # outfits play their second idle (idle_action_2) when no pose is chosen


class CreatorPoses:
    """The pose half of FaceMakeupDialog (see the module's notes)."""

    def _leisure_toggled(self, on):
        settings = self._settings()
        if settings is not None:
            settings.set(LEISURE_SETTING, on, True)
        self._pose_changed()

    def _fill_poses(self, sex):
        """The poses this sex has, in rarity order like the other lists; the chosen one stays when it is offered."""
        previous = self.pose.currentData()
        blocker = QtCore.QSignalBlocker(self.pose)
        self.pose.clear()
        self.pose.addItem("None", None)
        changes, worn = self._change_pose_clips(), self._worn_change_clips()
        self._offered_changes = worn
        for entry in self.options.get("poses", {}).get(sex, []):
            if entry["clip"].lower() in changes and entry["clip"].lower() not in worn:
                continue  # an outfit's change pose: only while that outfit is worn
            self.pose.addItem(entry["name"], entry["clip"])
            row = self.pose.count() - 1
            self.pose.setItemData(row, entry.get("local"), LOCAL_ROLE)
            self.pose.setItemData(row, entry.get("icon"), ICON_ROLE)
            self.pose.setItemData(row, entry.get("rarity"), RARITY_ROLE)
            self.pose.setItemData(row, tuple(entry.get("traits") or ()), TRAIT_ROLE)
            self.pose.setItemData(row, tuple(entry.get("tags") or ()), TAGS_ROLE)
        self.pose.setCurrentIndex(max(0, self.pose.findData(previous)))
        del blocker
        self._pose_sex = sex
        self._apply_item_icons()  # a refill (an outfit's change pose coming or going) gets its pictures back
        self._sort_lists()
        self._pose_changed()

    def _owl_preview(self) -> bool:
        """The owl just picked is landing on the hand: nothing else has changed since."""
        look = getattr(self, "_owl_look", None)
        if look is None:
            return False
        if look != self._look() or "owl" not in self.wardrobe or not self.wardrobe["owl"].currentData():
            self._owl_look = None
            if self.pose.currentData() == OWL_POSE:
                self._set_pose_quietly(None)  # something else changed: back to the outfit's own idle
            return False
        return True

    def _set_pose_quietly(self, clip: str | None):
        """Select a pose in the list (its tiles follow) without playing it: the caller updates the view."""
        self._pose_quiet = True
        try:
            self.pose.setCurrentIndex(max(0, self.pose.findData(clip)))
        finally:
            self._pose_quiet = False

    def _owl_picked(self, _index=None):
        """
        An owl picked in its list lands on the hand, then is held, and the owl pose shows as chosen; with None the
        owl goes away, and the owl pose with it.
        """
        quiet, self._owl_quiet = getattr(self, "_owl_quiet", False), False
        if quiet:
            return
        picked = bool(self.wardrobe["owl"].currentData())
        if picked or self.pose.currentData() == OWL_POSE:
            self._set_pose_quietly(OWL_POSE if picked else None)
        self._owl_look = self._look() if picked else None
        self._owl_restart = picked
        self._pose_changed()

    def _pose_changed(self, _index=None):
        if getattr(self, "_pose_quiet", False):
            return
        choice = self.pose.currentData()
        switching = getattr(self, "_hood_switch", None)
        if choice and str(choice).lower() in self._worn_change_clips():
            if not switching:
                self._start_hood_switch()
        elif switching:
            self._stop_hood_switch()
        owl = self.wardrobe.get("owl")
        if self.pose_clip_name() == OWL_POSE and owl is not None and not owl.currentData() and owl.count() > 1:
            # The owl pose needs an owl: the first one of the list, without its landing
            self._owl_quiet = True
            owl.setCurrentIndex(1)
        name = self.pose_clip_name()
        key = self._pose_key(name) if name else None
        if key is None or key in cache_of(self, "pose_clips"):
            self._update_3d()
            return
        loading = cache_of(self, "_loading_poses", kind=set)
        if key not in loading:
            loading.add(key)
            entry = self._pose_entry(name) or {}
            threading.Thread(
                target=_load_pose_worker,
                args=(self.library, key, self._signals, entry.get("props", []), entry.get("prop_files", [])),
                daemon=True,
            ).start()

    def _start_hood_switch(self):
        """
        An outfit's change pose picked while it is worn: its clip plays once, <clip>_off when the other look is on,
        <clip>_on when it is off; then the look stays so and the outfit's idle plays (_finish_hood_switch).
        """
        clothes = self.wardrobe.get("clothes")
        path = clothes.currentData() if clothes is not None else None
        clip = (self._outfit_transform() or {}).get("clip")
        if not path or not clip:
            return
        self._hood_switch = f"{clip}_on" if path in self.flipped else f"{clip}_off"
        self._hood_restart = True

    def _hood_timer(self) -> QtCore.QTimer:
        timer = self.__dict__.get("_hood_switch_timer")
        if timer is None:
            timer = self._hood_switch_timer = QtCore.QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._finish_hood_switch)
        return timer

    def _stop_hood_switch(self):
        """Another pose or outfit picked while the hood was changing: it stays as it was."""
        self._hood_switch = None
        self._hood_restart = False
        self._hood_timer().stop()

    def _finish_hood_switch(self):
        """The switch clip has played: the hood stays off (or on), kept with the look, and the idle plays again."""
        if not getattr(self, "_hood_switch", None):
            return
        self._stop_hood_switch()
        clothes = self.wardrobe.get("clothes")
        path = clothes.currentData() if clothes is not None else None
        if path:
            self.flipped ^= {path}
        self._set_pose_quietly(None)
        self._flips_changed()

    def _pose_loaded(self, key, loaded, error):
        self._loading_poses.discard(key)
        if error:
            self._set_notes(f"Pose {key[1]}: {error}")
        self.pose_clips[key] = loaded["clip"]
        cache_of(self, "pose_props")[key] = loaded["props"]
        self._update_3d()
