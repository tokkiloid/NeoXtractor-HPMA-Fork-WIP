"""
The file list as folders: a tree beside NeoXtractor's file list, built from the rows its filter leaves visible, so the
category list, the search box and the file-type boxes work on it unchanged. Picking a file in the tree picks its row in
the (hidden) list, so the preview, Open with, Extract and Rename are the list's own. A "Folders" box under the filters
switches between the two; folders are filled in when they are opened, so packs with tens of thousands of files stay
quick.

Laid out like the Characters tree: folders first with what they hold ("12 meshes · 30 textures"), and a folder's files
in Mesh / Textures / Metadata groups when it holds more than one kind, each file with its hash and pack.
"""

from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from core.logger import get_logger
from gui.utils.file_list_theme import BranchArrowTree, follow_file_list_theme, tree_icons

SETTING = "file_list.folders"
UNNAMED = "Unnamed"  # files the game's name lists don't cover (0x1a2b3c.png) gather here
ROW_ROLE = QtCore.Qt.ItemDataRole.UserRole
NODE_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1
GROUP_ROLE = QtCore.Qt.ItemDataRole.UserRole + 2  # a Mesh / Textures / Metadata group: its [(name, row)]
EXPAND_UP_TO = 300  # a search finding this many files or fewer opens every folder they are in
GROUP_OPEN_UP_TO = 200  # groups this small open with their folder, as in the Characters tree
TEXTURES = {"png", "jpeg", "jpg", "tga", "dds", "ktx", "pvr", "astc", "bmp"}
KINDS = ("Mesh", "Textures", "Metadata")


def install(app) -> None:
    for window in app.topLevelWidgets():
        if hasattr(window, "list_widget") and hasattr(window, "filter_checkbox_section"):
            FolderView(window)


def file_kind(name: str) -> str:
    """Mesh, Textures or Metadata (everything else), as the Characters tree groups files."""
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if extension == "mesh":
        return "Mesh"
    return "Textures" if extension in TEXTURES else "Metadata"


def _plural(count: int, word: str, words: str) -> str:
    return f"{count} {word if count == 1 else words}"


class _Node:
    """One folder: its subfolders by name, its files as (name, row) and what it holds, subfolders included."""

    __slots__ = ("folders", "files", "meshes", "textures", "total")

    def __init__(self):
        self.folders: dict[str, _Node] = {}
        self.files: list[tuple[str, int]] = []
        self.meshes = self.textures = self.total = 0

    def rows(self) -> list[int]:
        found = [row for _name, row in self.files]
        for folder in self.folders.values():
            found += folder.rows()
        return found

    def summary(self) -> str:
        """'3 meshes · 5 textures', or '12 files' for a folder with neither."""
        parts = [
            _plural(n, word, words)
            for n, word, words in ((self.meshes, "mesh", "meshes"), (self.textures, "texture", "textures"))
            if n
        ]
        return " · ".join(parts) if parts else _plural(self.total, "file", "files")


def _labels(files: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """Files sorted by name; a name the pack holds more than once is numbered: name (2), name (3)..."""
    files = sorted(files, key=lambda file: (file[0].lower(), file[1]))
    seen: dict[str, int] = {}
    labelled = []
    for name, row in files:
        seen[name.lower()] = seen.get(name.lower(), 0) + 1
        labelled.append((name if seen[name.lower()] == 1 else f"{name} ({seen[name.lower()]})", row))
    return labelled


class FolderView:
    """The tree, the "Folders" box and the hooks that keep the tree in step with the file list."""

    def __init__(self, window):
        from gui import addons

        self.window, self.files = window, window.list_widget
        self.tree = BranchArrowTree()
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.resizeSection(1, 190)
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemExpanded.connect(self._fill)
        self.tree.currentItemChanged.connect(self._picked)
        self.tree.itemDoubleClicked.connect(self._opened)
        follow_file_list_theme(self.tree)
        self.folder_icon, self.file_icon = tree_icons(self.tree)
        self.stack = addons.left_stack(window)
        self.stack.addWidget(self.tree)
        window.folder_view = self

        settings = QtWidgets.QApplication.instance().property("settings_manager")
        self.settings = settings
        on = bool(settings.get(SETTING, True)) if settings is not None else True
        self.box = QtWidgets.QCheckBox("Folders")
        self.box.setChecked(on)
        self.box.toggled.connect(self._toggled)
        window.filter_checkbox_section.addWidget(self.box, 0, 3)

        # The filter shows and hides the list's rows: the tree follows each time it runs
        entry_filter = window.filter
        filter_rows = entry_filter.apply_filter

        def apply_filter(*args, **kwargs):
            result = filter_rows(*args, **kwargs)
            self.rebuild()
            return result

        entry_filter.apply_filter = apply_filter
        # A new pack (or none) and a renamed file change what the tree lists
        load = self.files.refresh_npk_file
        self.files.refresh_npk_file = lambda *a, **k: (load(*a, **k), self.rebuild())[0]
        rename = self.files.show_rename_dialog
        self.files.show_rename_dialog = lambda *a, **k: (rename(*a, **k), self.rebuild())[0]
        window.entry_category_filter_combobox.currentIndexChanged.connect(lambda _index: self._show())
        self._show()

    # -- which of the two is shown

    def _page_shown(self) -> bool:
        from gui import addons

        return self.window.entry_category_filter_combobox.currentData() in addons.PAGES

    def _toggled(self, on: bool):
        if self.settings is not None:
            self.settings.set(SETTING, bool(on), True)
        if on:
            self.rebuild()
        self._show()

    def _show(self):
        page = self._page_shown()
        self.box.setVisible(not page)
        if not page:
            self.stack.setCurrentWidget(self.tree if self.box.isChecked() else self.files)

    # -- building

    def rebuild(self):
        """The tree from the rows the filter left visible; the picked file stays picked."""
        if not self.box.isChecked():
            return
        try:
            self._rebuild()
        except Exception:
            get_logger().exception("Could not list the files as folders")

    def _rebuild(self):
        model = self.files.model()
        keep = self.tree.currentItem().data(0, ROW_ROLE) if self.tree.currentItem() is not None else None
        self.tree.clear()
        self.root = _Node()
        if model is None:
            return
        count = 0
        for row in range(model.rowCount()):
            if self.files.isRowHidden(row):
                continue
            parts = self._parts(model, row)
            name = parts[-1]
            kind = file_kind(name)
            node = self.root
            chain = [node]
            for folder in parts[:-1]:
                node = node.folders.setdefault(folder, _Node())
                chain.append(node)
            node.files.append((name, row))
            for folder in chain:  # every folder up the way counts the file
                folder.total += 1
                folder.meshes += kind == "Mesh"
                folder.textures += kind == "Textures"
            count += 1
        self.tree.setUpdatesEnabled(False)
        try:
            self._add_children(self.tree.invisibleRootItem(), self.root)
            searching = bool(getattr(self.window.filter, "filter_string", ""))
            if searching and count <= EXPAND_UP_TO:
                self._expand_all(self.tree.invisibleRootItem())
            if keep is not None:
                self._select_row(keep)
        finally:
            self.tree.setUpdatesEnabled(True)

    @staticmethod
    def _parts(model, row: int) -> list[str]:
        """A file's folders and name; unnamed files (0x1a2b3c.png) under Unnamed."""
        name = model.get_filename(model.index(row)).replace("/", "\\")
        parts = [part for part in name.split("\\") if part] or [name]
        if len(parts) == 1 and name.lower().startswith("0x"):
            parts = [UNNAMED] + parts
        return parts

    def _add_children(self, parent: QtWidgets.QTreeWidgetItem, node: _Node):
        """A folder's subfolders (filled in when opened), then its files: in groups when there are several kinds."""
        folders = sorted(node.folders, key=lambda name: (name == UNNAMED, name.lower()))
        for name in folders:
            child = node.folders[name]
            item = QtWidgets.QTreeWidgetItem([name, child.summary()])
            item.setIcon(0, self.folder_icon)
            item.setData(0, NODE_ROLE, child)
            item.setChildIndicatorPolicy(QtWidgets.QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            parent.addChild(item)
        by_kind: dict[str, list] = {}
        for name, row in node.files:
            by_kind.setdefault(file_kind(name), []).append((name, row))
        if len(by_kind) <= 1:
            self._add_files(parent, node.files)
            return
        for kind in KINDS:
            if kind not in by_kind:
                continue
            group = QtWidgets.QTreeWidgetItem([kind, str(len(by_kind[kind]))])
            group.setIcon(0, self.folder_icon)
            group.setData(0, GROUP_ROLE, by_kind[kind])
            group.setChildIndicatorPolicy(QtWidgets.QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            parent.addChild(group)
            if len(by_kind[kind]) <= GROUP_OPEN_UP_TO:
                group.setExpanded(True)  # fills it

    def _add_files(self, parent: QtWidgets.QTreeWidgetItem, files: list[tuple[str, int]]):
        model = self.files.model()
        pack = getattr(model, "_npk_file", None)
        for label, row in _labels(files):
            index = model.data(model.index(row), QtCore.Qt.ItemDataRole.UserRole)
            detail = hex(getattr(index, "file_signature", 0)) if index is not None else ""
            if pack is not None and hasattr(pack, "source_label"):
                detail += " · " + pack.source_label(row)
            item = QtWidgets.QTreeWidgetItem([label, detail])
            item.setIcon(0, self.file_icon)
            item.setData(0, ROW_ROLE, row)
            item.setToolTip(1, detail)
            parent.addChild(item)

    def _fill(self, item: QtWidgets.QTreeWidgetItem):
        if item.childCount():
            return
        node, group = item.data(0, NODE_ROLE), item.data(0, GROUP_ROLE)
        if node is not None:
            self._add_children(item, node)
        elif group is not None:
            self._add_files(item, group)

    def _expand_all(self, parent: QtWidgets.QTreeWidgetItem):
        for index in range(parent.childCount()):
            child = parent.child(index)
            if child.data(0, NODE_ROLE) is not None or child.data(0, GROUP_ROLE) is not None:
                child.setExpanded(True)  # fills it
                self._expand_all(child)

    def _select_row(self, row: int):
        """Open the folders (and its group) down to a file and pick it."""
        model = self.files.model()
        parts = self._parts(model, row)
        parent = self.tree.invisibleRootItem()
        for folder in parts[:-1]:
            match = next(
                (
                    parent.child(i)
                    for i in range(parent.childCount())
                    if parent.child(i).data(0, NODE_ROLE) is not None and parent.child(i).text(0) == folder
                ),
                None,
            )
            if match is None:
                return
            match.setExpanded(True)
            parent = match
        kind = file_kind(parts[-1])
        for i in range(parent.childCount()):
            child = parent.child(i)
            if child.data(0, GROUP_ROLE) is not None and child.text(0) == kind:
                child.setExpanded(True)
                parent = child
                break
        for i in range(parent.childCount()):
            if parent.child(i).data(0, ROW_ROLE) == row:
                self.tree.blockSignals(True)
                self.tree.setCurrentItem(parent.child(i))
                self.tree.blockSignals(False)
                return

    # -- acting through the file list

    def picked_rows(self) -> list[int]:
        """The picked files and every file under the picked folders."""
        return self._rows(self.tree.selectedItems())

    def _rows(self, items) -> list[int]:
        """The files of the items: a folder or a group stands for every file under it."""
        rows = []
        for item in items:
            node, group = item.data(0, NODE_ROLE), item.data(0, GROUP_ROLE)
            if node is not None:
                rows += node.rows()
            elif group is not None:
                rows += [row for _name, row in group]
            else:
                rows.append(item.data(0, ROW_ROLE))
        return list(dict.fromkeys(row for row in rows if row is not None))

    def _picked(self, current, _previous):
        if current is None or current.data(0, ROW_ROLE) is None:
            return
        model = self.files.model()
        if model is not None:
            self.files.setCurrentIndex(model.index(current.data(0, ROW_ROLE)))  # the preview follows

    def _opened(self, item, _column):
        row = item.data(0, ROW_ROLE)
        model = self.files.model()
        if row is not None and model is not None:
            self.files.on_item_double_clicked(model.index(row))

    def _menu(self, position):
        """The file list's menu, for the picked files and every file under the picked folders."""
        model = self.files.model()
        rows = self.picked_rows()
        if model is None or not rows:
            return
        indexes = [model.index(row) for row in rows]
        menu = QtWidgets.QMenu(self.tree)
        menu.addAction("Extract").triggered.connect(lambda: self.files.extract_entries(indexes, decoded=True))
        if self.files._selection_has_decoded_entries(indexes):  # pylint: disable=protected-access
            raw = menu.addAction("Extract Raw")
            raw.triggered.connect(lambda: self.files.extract_entries(indexes, decoded=False))
        menu.addSeparator()
        from gui.utils.viewer import ALL_VIEWERS

        for viewer in ALL_VIEWERS:
            action = menu.addAction("Open in " + viewer.name)
            action.triggered.connect(lambda _checked=False, v=viewer: self.files.open_entries_with(indexes, v))
        if len(indexes) == 1:
            menu.addSeparator()
            menu.addAction("Rename").triggered.connect(lambda: self.files.show_rename_dialog(indexes[0]))
        from gui.widgets.scene_viewer import offer_scene_viewer

        offer_scene_viewer(menu, self.window)
        menu.exec(self.tree.viewport().mapToGlobal(position))
