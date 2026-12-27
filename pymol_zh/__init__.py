# -*- coding: utf-8 -*-
"""
PyMOL 中文界面插件 (PyMOL Chinese UI Plugin)

运行时将 Qt 菜单栏、对话框、弹出菜单与标准控件的英文标签替换为简体中文。
不修改 PyMOL 本体任何文件；删除插件后重启即恢复英文，并支持实时中英切换。

安装：Plugin > Plugin Manager > Install New Plugin，选择 pymol_zh.zip
调试日志：设置环境变量 PYMOL_ZH_DEBUG=1 可输出详细诊断日志。
"""

import functools
import importlib
import logging
import os
import re
import sys

from . import translations as _tr_mod

_IS_MACOS = sys.platform == "darwin"

# Qt C++ 动态属性键（生命周期绑定 QObject，避免 id() 复用串话、GC 丢失与重载分裂）
_PROP_ORIG = "_pymol_zh_orig"
_PROP_LAST = "_pymol_zh_last"
_PROP_TIP_ORIG = "_pymol_zh_tip_orig"
_PROP_TIP_LAST = "_pymol_zh_tip_last"
_PROP_TIP_WAS_DEFAULT = "_pymol_zh_tip_was_default"
_PROP_TITLE_ORIG = "_pymol_zh_title_orig"
_PROP_TITLE_LAST = "_pymol_zh_title_last"
_PROP_TAB_ORIG = "_pymol_zh_tab_orig"
_PROP_TAB_LAST = "_pymol_zh_tab_last"
_PROP_PH_ORIG = "_pymol_zh_ph_orig"
_PROP_PH_LAST = "_pymol_zh_ph_last"
_PROP_MENU_HOOKED = "_pymol_zh_menu_hooked"
_PROP_WIDGET_MENU_HOOKED = "_pymol_zh_widget_menu_hooked"
_PROP_TOGGLE_ACTION = "_pymol_zh_toggle_action"

# 挂在 QApplication 上的全局控制器槽位（支持 importlib.reload 无缝热替换）
_APP_CONTROLLER_ATTR = "_pymol_zh_controller"
_TOGGLE_MENU_LABEL = "中文界面开关 (Toggle Chinese UI)"

# 仅对 Qt 内置标准上下文启用 QTranslator，严禁拦截 "Form"/"Dialog" 以免误译 QComboBox 枚举或命令名
_QT_STANDARD_CONTEXTS = frozenset(
    (
        "QPlatformTheme",
        "QDialogButtonBox",
        "QMessageBox",
        "QFileDialog",
        "QLineEdit",
        "QWidgetTextControl",
    )
)

# 跳过翻译的敏感控件（防止破坏 PyMOL 内部按文本查找或污染命令预览/插件元数据）
_SKIP_TABWIDGET_NAMES = frozenset(("main_tab_bar",))
_SKIP_TABWIDGET_CLASSES = frozenset(("TabbedComponentsTabWidget",))
_SKIP_LABEL_PREFIXES = ("output_", "w_title", "w_version")

_LOGGED_ERRORS = set()
_logger = logging.getLogger("pymol_zh")
_QT_CACHE = None

# 兼容测试与外部访问（真实状态由活跃控制器维护）
_enabled = True
TRANSLATIONS = {}
QT_STANDARD_TRANSLATIONS = {}
_COMPILED_REGEX = ()


def _configure_logger():
    """配置分级日志，支持热重载时按 PYMOL_ZH_DEBUG 动态切换且不重复堆积 handler。"""
    debug = os.environ.get("PYMOL_ZH_DEBUG", "").strip().lower() in ("1", "true", "yes", "on")
    for h in list(_logger.handlers):
        if getattr(h, "_pymol_zh_owned", False):
            _logger.removeHandler(h)
    if debug:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("[pymol_zh] %(levelname)s: %(message)s"))
        h._pymol_zh_owned = True
        _logger.addHandler(h)
        _logger.setLevel(logging.DEBUG)
    else:
        h = logging.NullHandler()
        h._pymol_zh_owned = True
        _logger.addHandler(h)
        _logger.setLevel(logging.WARNING)


def _refresh_translations(reload_module=False):
    """加载或热重载词典模块并重新编译正则表。"""
    global TRANSLATIONS, QT_STANDARD_TRANSLATIONS, _COMPILED_REGEX
    if reload_module:
        try:
            importlib.reload(_tr_mod)
        except Exception as exc:
            _log_exc("reload_translations", exc)
    TRANSLATIONS = _tr_mod.TRANSLATIONS
    QT_STANDARD_TRANSLATIONS = _tr_mod.QT_STANDARD_TRANSLATIONS
    _COMPILED_REGEX = tuple(
        (re.compile(pattern), repl) for pattern, repl in _tr_mod.REGEX_TRANSLATIONS
    )


def _log_exc(where, exc):
    """区分已销毁 Qt 对象（静默跳过）与未预期异常（限频记录，避免黑盒吞错）。"""
    if isinstance(exc, RuntimeError) and "deleted" in str(exc).lower():
        return
    key = (where, type(exc).__name__)
    if key not in _LOGGED_ERRORS:
        _LOGGED_ERRORS.add(key)
        if _logger.isEnabledFor(logging.DEBUG):
            _logger.debug("%s failed: %s", where, exc, exc_info=True)
        else:
            _logger.warning("%s failed (%s: %s)", where, type(exc).__name__, exc)


def _qt():
    """缓存返回 (QtCore, QtGui, QtWidgets, PYQT_NAME)，避免重复 import。"""
    global _QT_CACHE
    if _QT_CACHE is not None:
        return _QT_CACHE
    try:
        from pymol import Qt as pymol_qt

        _QT_CACHE = (
            pymol_qt.QtCore,
            pymol_qt.QtGui,
            pymol_qt.QtWidgets,
            str(getattr(pymol_qt, "PYQT_NAME", "")),
        )
        return _QT_CACHE
    except Exception as exc:
        _log_exc("import pymol.Qt", exc)
        return None


def _get_app():
    qt = _qt()
    if qt is None:
        return None
    return qt[2].QApplication.instance()


def _get_active_controller():
    app = _get_app()
    return getattr(app, _APP_CONTROLLER_ATTR, None) if app is not None else None


def _strip_mnemonic(text):
    """剥离 Qt 单个 '&' 助记符（仅限 & 后紧跟非空白字符）并还原 '&&' -> '&'。"""
    out = []
    mnemonic = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "&":
            if i + 1 < n and text[i + 1] == "&":
                out.append("&")
                i += 2
            elif i + 1 < n and not text[i + 1].isspace():
                nxt = text[i + 1]
                if mnemonic is None and nxt.isascii() and nxt.isalnum():
                    mnemonic = nxt.upper()
                out.append(nxt)
                i += 2
            else:
                out.append("&")
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out), mnemonic


def _format_zh_mnemonic(zh, mnemonic):
    """按平台规范格式化助记符：macOS 保持纯净中文，Win/Linux 在省略号前插入 (&X)。"""
    zh = zh.replace("&", "&&")
    if not mnemonic or _IS_MACOS:
        return zh
    for suffix in ("...", "\u2026"):
        if zh.endswith(suffix):
            return "%s(&%s)%s" % (zh[:-len(suffix)], mnemonic, suffix)
    return "%s(&%s)" % (zh, mnemonic)


def _qt_default_action_tooltip(text):
    """近似 Qt C++ qt_strippedText：用于识别 QAction 是否仍使用默认继承 tooltip。"""
    plain, _ = _strip_mnemonic(text)
    stripped = plain.strip()
    if stripped.endswith("..."):
        stripped = stripped[:-3].rstrip()
    elif stripped.endswith("\u2026"):
        stripped = stripped[:-1].rstrip()
    return stripped


def _tr(text, preserve_mnemonic=False):
    """将英文原文查表或正则翻译为简体中文；未命中返回 None。"""
    if not text or not isinstance(text, str):
        return None
    plain, mnemonic = _strip_mnemonic(text)
    zh = TRANSLATIONS.get(plain)
    if zh is None:
        zh = TRANSLATIONS.get(text)
    if zh is None:
        for pat, repl in _COMPILED_REGEX:
            m = pat.match(plain)
            if m is not None:
                zh = m.expand(repl)
                break
    if not zh or zh == plain:
        return None
    return _format_zh_mnemonic(zh, mnemonic) if preserve_mnemonic else zh


def _set_prop_if_changed(obj, key, value):
    """仅当动态属性变化时才调用 setProperty，避免多余的 QDynamicPropertyChangeEvent。"""
    if obj.property(key) != value:
        obj.setProperty(key, value)


def _is_under_menubar(widget):
    """判断 widget（尤其是 QMenu）是否隶属于主菜单栏，避免触碰 macOS 原生菜单栏。"""
    qt = _qt()
    if qt is None:
        return True
    qmenubar_cls = qt[2].QMenuBar
    cur = widget
    for _ in range(16):
        if cur is None:
            return False
        if isinstance(cur, qmenubar_cls):
            return True
        try:
            cur = cur.parentWidget()
        except Exception:
            break
    return False


def _is_protected_tab_widget(tab_widget):
    try:
        return (
            tab_widget.objectName() in _SKIP_TABWIDGET_NAMES
            or type(tab_widget).__name__ in _SKIP_TABWIDGET_CLASSES
        )
    except Exception:
        return False


def _is_protected_label(label, qtabbar_cls):
    try:
        name = label.objectName() or ""
        if name.startswith(_SKIP_LABEL_PREFIXES):
            return True
        parent = label.parentWidget()
        return parent is not None and isinstance(parent, qtabbar_cls)
    except Exception:
        return False


def _dispatch_toggle(*_args):
    ctrl = _get_active_controller()
    if ctrl is not None:
        try:
            ctrl.toggle()
        except Exception as exc:
            _log_exc("dispatch_toggle", exc)


def _make_qt_translator(untranslated_sentinel):
    qt = _qt()
    if qt is None:
        return None
    QtCore = qt[0]

    class _PyMOLQtTranslator(QtCore.QTranslator):
        def isEmpty(self):
            return False

        def translate(self, context, sourceText, disambiguation=None, n=-1):
            if context not in _QT_STANDARD_CONTEXTS or not sourceText:
                return untranslated_sentinel
            plain, mnemonic = _strip_mnemonic(sourceText)
            zh = QT_STANDARD_TRANSLATIONS.get(plain)
            if not zh:
                return untranslated_sentinel
            return _format_zh_mnemonic(zh, mnemonic)

    return _PyMOLQtTranslator()


def _make_menu_dispatcher(controller):
    """使用 QObject + self.sender() 派发动态菜单信号，跨 PyQt/PySide 免疫 wrapper GC 且可干净断开。"""
    qt = _qt()
    if qt is None:
        return None
    QtCore = qt[0]

    class _MenuDispatcher(QtCore.QObject):
        def on_about_to_show(self):
            menu = self.sender()
            if menu is not None:
                controller.apply_menu(menu)

        def on_widget_menu_shown(self):
            menu = self.sender()
            if menu is not None:
                controller.apply_widget_menu(menu)

    return _MenuDispatcher()


def _make_show_filter(controller):
    qt = _qt()
    if qt is None:
        return None
    QtCore, _, QtWidgets, _ = qt
    event_show = getattr(QtCore.QEvent, "Show", None)
    if event_show is None:
        event_show = QtCore.QEvent.Type.Show

    qwidget_cls = QtWidgets.QWidget
    qmenu_cls = QtWidgets.QMenu
    qdock_cls = QtWidgets.QDockWidget

    class _ShowEventFilter(QtCore.QObject):
        def eventFilter(self, obj, event):
            # 热路径：99.9% 非 Show 事件在首行整型比对即短路返回
            if event.type() != event_show:
                return False
            try:
                if not isinstance(obj, qwidget_cls):
                    return False
                if isinstance(obj, qmenu_cls):
                    # 仅处理非菜单栏的独立弹出/右键菜单（含直接布局按钮的 QMenu 子类）
                    if not _is_under_menubar(obj):
                        controller.apply_widget_menu(obj)
                elif obj.isWindow() or isinstance(obj, qdock_cls):
                    controller.apply_widget_tree(obj)
                    controller.hook_menus(obj)
            except Exception as exc:
                _log_exc("ShowEventFilter", exc)
            return False

    return _ShowEventFilter()


class _Controller:
    """插件运行时单例控制器，支持中英双向完整切换与 importlib.reload 热替换。"""

    def __init__(self, enabled=True):
        self.enabled = bool(enabled)
        self._translator = None
        self._show_filter = None
        self._dispatcher = None
        self._installed_app = None

    def _sync_text(
        self,
        obj,
        current_text,
        setter,
        orig_prop=_PROP_ORIG,
        last_prop=_PROP_LAST,
        preserve_mnemonic=False,
    ):
        """
        基于 QObject 动态属性的双向文本同步算法：
        - 检测 PyMOL 外部动态改写（Edit > Undo <op>、SHOW/HIDE INSPECTOR 等），
          及时刷新原文缓存，绝不把旧缓存倒扣回去；
        - 切回英文时精准还原最新原文；
        - 跨 reload 保留原文，不会把已翻译中文错存为原文。
        """
        orig = obj.property(orig_prop)
        last_zh = obj.property(last_prop)
        if not isinstance(orig, str):
            orig = None
        if not isinstance(last_zh, str):
            last_zh = None

        if orig is None or (current_text != orig and current_text != last_zh):
            orig = current_text
            _set_prop_if_changed(obj, orig_prop, orig)
            _set_prop_if_changed(obj, last_prop, None)
            last_zh = None

        if self.enabled:
            zh = _tr(orig, preserve_mnemonic=preserve_mnemonic)
            if zh:
                if current_text != zh:
                    setter(zh)
                _set_prop_if_changed(obj, last_prop, zh)
                return True, orig
            return False, orig

        if orig is not None and current_text != orig and last_zh is not None:
            setter(orig)
        _set_prop_if_changed(obj, last_prop, None)
        return False, orig

    def _lock_macos_menu_role(self, action, orig_text):
        """在 macOS 修改 Quit/About/Preferences 文本前锁定 MenuRole（兼容 PyQt5/PyQt6/PySide）。"""
        if not _IS_MACOS:
            return
        try:
            qaction_cls = type(action)
            role_enum = getattr(qaction_cls, "MenuRole", qaction_cls)
            if action.menuRole() != role_enum.TextHeuristicRole:
                return
            plain, _ = _strip_mnemonic(orig_text)
            if plain in ("Quit", "Exit"):
                action.setMenuRole(role_enum.QuitRole)
            elif plain in ("About PyMOL", "About"):
                action.setMenuRole(role_enum.AboutRole)
            elif plain in ("Preferences", "Preferences..."):
                action.setMenuRole(role_enum.PreferencesRole)
        except Exception as exc:
            _log_exc("_lock_macos_menu_role", exc)

    def apply_action(self, action):
        try:
            if action.isSeparator() or action.property(_PROP_TOGGLE_ACTION):
                return
            text = action.text()
        except Exception as exc:
            _log_exc("apply_action.read", exc)
            return
        if not text:
            return

        # 在 setText 前读取默认 tooltip 状态（兼容动态改写如 Edit > Undo <op> 不破坏 was_default）
        prev_orig = action.property(_PROP_ORIG)
        last_zh = action.property(_PROP_LAST)
        if not isinstance(prev_orig, str):
            prev_orig = None
        if not isinstance(last_zh, str):
            last_zh = None
        is_new_or_updated = prev_orig is None or (text != prev_orig and text != last_zh)

        if is_new_or_updated:
            plain_orig, _ = _strip_mnemonic(text)
            default_tip = _qt_default_action_tooltip(text)
            prev_was_default = action.property(_PROP_TIP_WAS_DEFAULT) is True
            prev_plain = _strip_mnemonic(prev_orig)[0] if prev_orig else None
            try:
                cur_tip = action.toolTip()
            except Exception:
                cur_tip = ""
            # 若之前是默认 tooltip 且当前 tooltip 正是插件上次为其设的旧英文原名，则仍视为默认 tooltip
            was_default = (
                (not cur_tip)
                or (cur_tip in (plain_orig, default_tip))
                or (prev_was_default and prev_plain is not None and cur_tip == prev_plain)
            )
            _set_prop_if_changed(action, _PROP_TIP_WAS_DEFAULT, was_default)
            if not was_default:
                _set_prop_if_changed(action, _PROP_TIP_ORIG, cur_tip)
                _set_prop_if_changed(action, _PROP_TIP_LAST, None)
            self._lock_macos_menu_role(action, text)

        translated, final_orig = self._sync_text(
            action, text, action.setText, preserve_mnemonic=True
        )

        # 维护菜单项 tooltip：默认 tooltip 在中文模式下保留英文原名，切回英文或未命中词典时清空恢复默认
        try:
            was_default = action.property(_PROP_TIP_WAS_DEFAULT) is True
            if was_default:
                if self.enabled and translated and final_orig:
                    plain_orig, _ = _strip_mnemonic(final_orig)
                    if action.toolTip() != plain_orig:
                        action.setToolTip(plain_orig)
                else:
                    if action.toolTip() != _qt_default_action_tooltip(action.text()):
                        action.setToolTip("")
            else:
                cur_tip = action.toolTip()
                if cur_tip:
                    self._sync_text(
                        action,
                        cur_tip,
                        action.setToolTip,
                        orig_prop=_PROP_TIP_ORIG,
                        last_prop=_PROP_TIP_LAST,
                        preserve_mnemonic=False,
                    )
        except Exception as exc:
            _log_exc("apply_action.tooltip", exc)

    def apply_menu(self, menu, _visited=None):
        """
        只翻译菜单内 QAction 文本与 QWidgetAction 内嵌控件。
        红线：绝不对任何子菜单调用 QMenu.setTitle()，避免 macOS 将子菜单顶到原生顶级菜单栏。
        """
        qt = _qt()
        if qt is None or menu is None:
            return
        if _visited is None:
            _visited = set()
        mid = id(menu)
        if mid in _visited:
            return
        _visited.add(mid)

        qwidget_action_cls = qt[2].QWidgetAction
        try:
            actions = menu.actions()
        except Exception as exc:
            _log_exc("apply_menu.actions", exc)
            return

        for action in actions:
            self.apply_action(action)
            if isinstance(action, qwidget_action_cls):
                try:
                    w = action.defaultWidget()
                    if w is not None:
                        self.apply_widget_tree(w)
                except Exception as exc:
                    _log_exc("apply_menu.widget_action", exc)
            try:
                sub = action.menu()
            except Exception:
                sub = None
            if sub is not None:
                self.hook_menu(sub)
                self.apply_menu(sub, _visited)

    def apply_widget_menu(self, menu):
        """翻译 WidgetMenu（Draw/Ray）以及直接布局按钮/标签的非菜单栏 QMenu 子类。"""
        self.apply_menu(menu)
        qt = _qt()
        if qt is None or menu is None:
            return
        QtWidgets = qt[2]
        try:
            for child in menu.findChildren(QtWidgets.QWidget):
                if child.parentWidget() is menu and not isinstance(child, QtWidgets.QMenu):
                    self.apply_widget_tree(child)
        except Exception as exc:
            _log_exc("apply_widget_menu", exc)

    def _sync_widget_tooltip(self, widget):
        try:
            tip = widget.toolTip()
            if tip:
                self._sync_text(
                    widget,
                    tip,
                    widget.setToolTip,
                    orig_prop=_PROP_TIP_ORIG,
                    last_prop=_PROP_TIP_LAST,
                    preserve_mnemonic=False,
                )
        except Exception as exc:
            _log_exc("sync_widget_tooltip", exc)

    def _sync_window_title(self, widget):
        try:
            title = widget.windowTitle()
            if title:
                self._sync_text(
                    widget,
                    title,
                    widget.setWindowTitle,
                    orig_prop=_PROP_TITLE_ORIG,
                    last_prop=_PROP_TITLE_LAST,
                    preserve_mnemonic=False,
                )
        except Exception as exc:
            _log_exc("sync_window_title", exc)

    def apply_widget_tree(self, widget, _visited=None):
        """安全翻译对话框、Dock 或面板控件树（严禁修改 QComboBox 数据与敏感动态文本）。"""
        qt = _qt()
        if qt is None or widget is None:
            return
        QtWidgets = qt[2]
        if isinstance(widget, QtWidgets.QMenu):
            return

        if _visited is not None:
            wid = id(widget)
            if wid in _visited:
                return
            _visited.add(wid)

        self._sync_window_title(widget)

        text_types = (
            QtWidgets.QLabel,
            QtWidgets.QPushButton,
            QtWidgets.QToolButton,
            QtWidgets.QCheckBox,
            QtWidgets.QRadioButton,
        )
        qtabwidget_cls = QtWidgets.QTabWidget
        qgroupbox_cls = QtWidgets.QGroupBox
        qdock_cls = QtWidgets.QDockWidget
        qlabel_cls = QtWidgets.QLabel
        qtabbar_cls = QtWidgets.QTabBar
        qlineedit_cls = QtWidgets.QLineEdit
        qmenu_cls = QtWidgets.QMenu

        candidates = [widget]
        try:
            candidates.extend(widget.findChildren(QtWidgets.QWidget))
        except Exception as exc:
            _log_exc("apply_widget_tree.findChildren", exc)

        for child in candidates:
            if isinstance(child, qmenu_cls):
                continue
            if _visited is not None and child is not widget:
                cid = id(child)
                if cid in _visited:
                    continue
                _visited.add(cid)
            try:
                if child is not widget and (isinstance(child, qdock_cls) or child.isWindow()):
                    self._sync_window_title(child)

                if isinstance(child, qtabwidget_cls):
                    if not _is_protected_tab_widget(child):
                        for i in range(child.count()):
                            page = child.widget(i)
                            tab_text = child.tabText(i)
                            if page is not None and tab_text:
                                self._sync_text(
                                    page,
                                    tab_text,
                                    lambda val, tw=child, idx=i: tw.setTabText(idx, val),
                                    orig_prop=_PROP_TAB_ORIG,
                                    last_prop=_PROP_TAB_LAST,
                                    preserve_mnemonic=True,
                                )
                    self._sync_widget_tooltip(child)
                    continue

                if isinstance(child, qgroupbox_cls):
                    gtitle = child.title()
                    if gtitle:
                        self._sync_text(
                            child, gtitle, child.setTitle, preserve_mnemonic=True
                        )
                    self._sync_widget_tooltip(child)
                    continue

                if isinstance(child, text_types):
                    if isinstance(child, qlabel_cls):
                        if _is_protected_label(child, qtabbar_cls):
                            self._sync_widget_tooltip(child)
                            continue
                        use_mnem = child.buddy() is not None
                    else:
                        use_mnem = True
                    text = child.text()
                    if text:
                        self._sync_text(
                            child, text, child.setText, preserve_mnemonic=use_mnem
                        )
                    self._sync_widget_tooltip(child)
                    continue

                if isinstance(child, qlineedit_cls):
                    # 绝不修改 QLineEdit 用户输入 text()，仅翻译占位提示 placeholderText()
                    ph = child.placeholderText()
                    if ph:
                        self._sync_text(
                            child,
                            ph,
                            child.setPlaceholderText,
                            orig_prop=_PROP_PH_ORIG,
                            last_prop=_PROP_PH_LAST,
                            preserve_mnemonic=False,
                        )
                    self._sync_widget_tooltip(child)
                    continue

                # 其他控件（含 QComboBox / QSpinBox 等）：严禁改动选项值，仅同步 toolTip
                self._sync_widget_tooltip(child)
            except Exception as exc:
                _log_exc("apply_widget_tree.child", exc)

    def hook_menu(self, menu):
        """挂载动态菜单显示钩子（使用 QObject 派发器 + self.sender()，支持卸载与跨 PySide 稳定）。"""
        if menu is None or self._dispatcher is None:
            return
        try:
            if hasattr(menu, "widgetMenuShown"):
                if menu.property(_PROP_WIDGET_MENU_HOOKED) != id(self._dispatcher):
                    menu.setProperty(_PROP_WIDGET_MENU_HOOKED, id(self._dispatcher))
                    menu.widgetMenuShown.connect(self._dispatcher.on_widget_menu_shown)
                return
            if menu.property(_PROP_MENU_HOOKED) == id(self._dispatcher):
                return
            menu.setProperty(_PROP_MENU_HOOKED, id(self._dispatcher))
            menu.aboutToShow.connect(self._dispatcher.on_about_to_show)
        except Exception as exc:
            _log_exc("hook_menu", exc)

    def hook_menus(self, root):
        qt = _qt()
        if qt is None or root is None:
            return
        qmenu_cls = qt[2].QMenu
        menus = [root] if isinstance(root, qmenu_cls) else []
        try:
            menus.extend(root.findChildren(qmenu_cls))
        except Exception as exc:
            _log_exc("hook_menus.findChildren", exc)
        for menu in menus:
            self.hook_menu(menu)

    def find_main_window(self):
        app = _get_app()
        qt = _qt()
        if app is None or qt is None:
            return None
        qmainwindow_cls = qt[2].QMainWindow
        try:
            for w in app.topLevelWidgets():
                if isinstance(w, qmainwindow_cls) and w.menuBar() is not None:
                    return w
        except Exception as exc:
            _log_exc("find_main_window", exc)
        return None

    def sync_translator(self):
        """按当前状态安装/卸载 Qt 标准控件 QTranslator，并做跨绑定安全回退探针自检。"""
        app = _get_app()
        qt = _qt()
        if app is None or qt is None:
            return
        QtCore, _, _, pyqt_name = qt
        try:
            if self._translator is not None:
                app.removeTranslator(self._translator)
            if not self.enabled:
                return

            # PyQt5/6 默认 None（null QString），PySide 默认 ""；逐个探针验证防跨绑定清空 UI
            candidates = (None, "") if pyqt_name.startswith("PyQt") else ("", None)
            if self._translator is not None:
                app.installTranslator(self._translator)
                if QtCore.QCoreApplication.translate("__pymol_zh_probe__", "__probe__") == "__probe__":
                    return
                app.removeTranslator(self._translator)
                self._translator = None

            for sentinel in candidates:
                tr = _make_qt_translator(sentinel)
                if tr is None:
                    break
                app.installTranslator(tr)
                try:
                    probe_ok = (
                        QtCore.QCoreApplication.translate("__pymol_zh_probe__", "__probe__")
                        == "__probe__"
                    )
                    std_ok = (
                        QtCore.QCoreApplication.translate("QPlatformTheme", "OK")
                        == QT_STANDARD_TRANSLATIONS["OK"]
                    )
                except Exception:
                    probe_ok = False
                    std_ok = False
                if probe_ok and std_ok:
                    self._translator = tr
                    return
                app.removeTranslator(tr)
            _logger.warning("QTranslator fallback probe failed; standard Qt widgets will use tree pass.")
        except Exception as exc:
            _log_exc("sync_translator", exc)

    def translate_all(self):
        """同步全量菜单栏、主窗口控件树与全部顶层窗口（含隐藏复用对话框，去重防双遍历）。"""
        win = self.find_main_window()
        if win is None:
            return False

        try:
            for action in win.menuBar().actions():
                self.apply_action(action)
                try:
                    menu = action.menu()
                except Exception:
                    menu = None
                if menu is not None:
                    self.hook_menu(menu)
                    self.apply_menu(menu)
        except Exception as exc:
            _log_exc("translate_all.menubar", exc)

        visited = set()
        self.apply_widget_tree(win, _visited=visited)
        self.hook_menus(win)

        app = _get_app()
        qt = _qt()
        if app is not None and qt is not None:
            qmenu_cls = qt[2].QMenu
            try:
                for w in app.topLevelWidgets():
                    if w is win:
                        continue
                    if isinstance(w, qmenu_cls):
                        if not _is_under_menubar(w):
                            self.apply_widget_menu(w)
                    else:
                        self.apply_widget_tree(w, _visited=visited)
                        self.hook_menus(w)
            except Exception as exc:
                _log_exc("translate_all.topLevelWidgets", exc)
        return True

    def install(self):
        app = _get_app()
        if app is None:
            return
        self._installed_app = app
        self._dispatcher = _make_menu_dispatcher(self)
        self.sync_translator()
        try:
            self._show_filter = _make_show_filter(self)
            if self._show_filter is not None:
                app.installEventFilter(self._show_filter)
        except Exception as exc:
            _log_exc("install.show_filter", exc)

    def uninstall_runtime(self):
        """卸载本控制器的 QTranslator、事件过滤器与信号派发器（用于 reload 平滑热替换）。"""
        app = self._installed_app or _get_app()
        if app is not None:
            try:
                if self._translator is not None:
                    app.removeTranslator(self._translator)
            except Exception as exc:
                _log_exc("uninstall.translator", exc)
            try:
                if self._show_filter is not None:
                    app.removeEventFilter(self._show_filter)
            except Exception as exc:
                _log_exc("uninstall.show_filter", exc)
        if self._dispatcher is not None:
            try:
                self._dispatcher.deleteLater()
            except Exception as exc:
                _log_exc("uninstall.dispatcher", exc)
        self._show_filter = None
        self._dispatcher = None

    def toggle(self):
        global _enabled
        self.enabled = not self.enabled
        _enabled = self.enabled
        self.sync_translator()
        self.translate_all()
        msg = "PyMOL 中文界面: %s" % ("已启用" if self.enabled else "已关闭 (English)")
        try:
            print(msg)
        except UnicodeEncodeError:
            print("PyMOL Chinese UI: %s" % ("enabled" if self.enabled else "disabled"))


def _apply_form_target(target):
    """辅助函数：翻译表单容器并同步继承内嵌 widget 的窗口标题原文（防浮动 Dock 标题污染）。"""
    ctrl = _get_active_controller()
    if ctrl is None or target is None:
        return
    qt = _qt()
    try:
        if qt is not None and isinstance(target, qt[2].QDockWidget):
            inner = target.widget()
            if inner is not None and target.property(_PROP_TITLE_ORIG) is None:
                inner_orig = inner.property(_PROP_TITLE_ORIG)
                inner_last = inner.property(_PROP_TITLE_LAST)
                if isinstance(inner_orig, str) and target.windowTitle() in (inner_orig, inner_last):
                    _set_prop_if_changed(target, _PROP_TITLE_ORIG, inner_orig)
                    _set_prop_if_changed(target, _PROP_TITLE_LAST, inner_last)
        ctrl.apply_widget_tree(target)
        ctrl.hook_menus(target)
    except Exception as exc:
        _log_exc("_apply_form_target", exc)


def _install_method_hook(owner, attr_name, orig_attr, make_wrapper):
    """通用可热升级 monkeypatch 注册器：保存原始函数引用，重载时可直接刷新 wrapper。"""
    if not hasattr(owner, attr_name):
        return
    orig = getattr(owner, orig_attr, None)
    if orig is None:
        orig = getattr(owner, attr_name)
        setattr(owner, orig_attr, orig)
    wrapper = make_wrapper(orig)
    setattr(owner, attr_name, wrapper)


def _hook_form_loaders():
    """
    安装 4 处表单加载钩子（通过活跃控制器间接派发，重载时刷新 wrapper 而不叠加嵌套）：
    1. pymol.Qt.utils.loadUi（第三方插件 / 未编译 .ui 回退）
    2. pmg_qt.pymol_qt_gui.PyMOLQtGUI.load_form（PyMOL 3.x 内置预编译表单与 pluginitem）
    3. pmg_qt.file_dialogs.load_form（Movie Export 表单）
    4. pmg_qt.timeline.widgets.load_form（Timeline 公开表单加载器，含浮动 QDockWidget）
    """
    # 1. pymol.Qt.utils.loadUi
    try:
        from pymol.Qt import utils as qt_utils

        def _wrap_load_ui(orig):
            @functools.wraps(orig)
            def load_ui_wrapper(*args, **kwargs):
                result = orig(*args, **kwargs)
                target = (
                    args[1]
                    if len(args) >= 2 and args[1] is not None
                    else kwargs.get("widget") or kwargs.get("baseinstance") or result
                )
                _apply_form_target(target)
                return result

            return load_ui_wrapper

        _install_method_hook(qt_utils, "loadUi", "_pymol_zh_orig_loadUi", _wrap_load_ui)
    except Exception as exc:
        _log_exc("hook_load_ui", exc)

    # 2. PyMOLQtGUI.load_form
    try:
        from pmg_qt import pymol_qt_gui

        gui_cls = getattr(pymol_qt_gui, "PyMOLQtGUI", None)
        if gui_cls is not None:
            def _wrap_gui_load_form(orig):
                @functools.wraps(orig)
                def load_form_wrapper(self_gui, *args, **kwargs):
                    form = orig(self_gui, *args, **kwargs)
                    _apply_form_target(getattr(form, "_dialog", None))
                    return form

                return load_form_wrapper

            _install_method_hook(
                gui_cls, "load_form", "_pymol_zh_orig_load_form", _wrap_gui_load_form
            )
    except Exception as exc:
        _log_exc("hook_pymol_qt_gui_load_form", exc)

    # 3. pmg_qt.file_dialogs.load_form
    try:
        from pmg_qt import file_dialogs

        def _wrap_fd_load_form(orig):
            @functools.wraps(orig)
            def fd_load_form_wrapper(*args, **kwargs):
                form = orig(*args, **kwargs)
                _apply_form_target(getattr(form, "_dialog", None))
                return form

            return fd_load_form_wrapper

        _install_method_hook(
            file_dialogs, "load_form", "_pymol_zh_orig_load_form", _wrap_fd_load_form
        )
    except Exception as exc:
        _log_exc("hook_file_dialogs_load_form", exc)

    # 4. pmg_qt.timeline.widgets.load_form（公开入口，避免在浮动 QDockWidget 创建前污染标题）
    try:
        from pmg_qt.timeline import widgets as timeline_widgets

        # 若此前旧版曾 hook 过私有函数 _load_form_from_pmq_qt，先还原以免污染浮动框标题
        orig_priv = getattr(timeline_widgets, "_pymol_zh_orig_load_form", None)
        if orig_priv is not None and hasattr(timeline_widgets, "_load_form_from_pmq_qt"):
            timeline_widgets._load_form_from_pmq_qt = orig_priv
            timeline_widgets._pymol_zh_loadform_hooked = False

        def _wrap_tl_load_form(orig):
            @functools.wraps(orig)
            def tl_load_form_wrapper(*args, **kwargs):
                form = orig(*args, **kwargs)
                _apply_form_target(getattr(form, "dialog_widget", None))
                return form

            return tl_load_form_wrapper

        _install_method_hook(
            timeline_widgets, "load_form", "_pymol_zh_orig_public_load_form", _wrap_tl_load_form
        )
    except Exception as exc:
        _log_exc("hook_timeline_load_form", exc)


def _iter_menubar_actions(menubar):
    """递归遍历菜单栏下全部 QAction（不依赖 Qt parent 归属）。"""
    seen = set()

    def _walk(actions):
        for act in actions:
            aid = id(act)
            if aid in seen:
                continue
            seen.add(aid)
            yield act
            try:
                sub = act.menu()
            except Exception:
                sub = None
            if sub is not None:
                try:
                    yield from _walk(sub.actions())
                except Exception:
                    pass

    try:
        yield from _walk(menubar.actions())
    except Exception:
        pass


def _rebind_toggle_action(action):
    """标记开关菜单项并安全断开旧版残留连接后重连当前 _dispatch_toggle（防 v1 升级 NameError）。"""
    _set_prop_if_changed(action, _PROP_TOGGLE_ACTION, True)
    try:
        action.triggered.disconnect()
    except TypeError:
        pass
    except Exception as exc:
        _log_exc("disconnect_old_toggle_action", exc)
    try:
        action.triggered.connect(_dispatch_toggle)
    except Exception as exc:
        _log_exc("connect_toggle_action", exc)


def _ensure_toggle_menu_item(ctrl):
    """确保 Plugin 菜单中存在且仅存在一个指向当前控制器的「中文界面开关」菜单项。"""
    win = ctrl.find_main_window()
    if win is not None:
        try:
            for action in _iter_menubar_actions(win.menuBar()):
                if action.property(_PROP_TOGGLE_ACTION) or action.text() == _TOGGLE_MENU_LABEL:
                    _rebind_toggle_action(action)
                    return
        except Exception as exc:
            _log_exc("find_existing_toggle_action", exc)

    try:
        from pymol.plugins import addmenuitemqt

        addmenuitemqt(_TOGGLE_MENU_LABEL, _dispatch_toggle)
    except Exception as exc:
        _log_exc("addmenuitemqt", exc)
        return

    win = ctrl.find_main_window()
    if win is not None:
        try:
            for action in _iter_menubar_actions(win.menuBar()):
                if action.text() == _TOGGLE_MENU_LABEL:
                    _set_prop_if_changed(action, _PROP_TOGGLE_ACTION, True)
                    break
        except Exception as exc:
            _log_exc("mark_toggle_action", exc)


def _toggle():
    """兼容旧入口的切换函数。"""
    _dispatch_toggle()


def _init_in_gui_thread():
    global _enabled
    qt_app = _get_app()
    if qt_app is None:
        return

    # 覆盖安装/热重载场景：平滑卸载旧控制器并同步重载 translations.py
    old_ctrl = getattr(qt_app, _APP_CONTROLLER_ATTR, None)
    is_reload = old_ctrl is not None
    prev_enabled = getattr(old_ctrl, "enabled", _enabled) if is_reload else _enabled
    if is_reload:
        try:
            old_ctrl.uninstall_runtime()
        except Exception as exc:
            _log_exc("uninstall_previous_controller", exc)

    _configure_logger()
    _refresh_translations(reload_module=is_reload)

    ctrl = _Controller(enabled=prev_enabled)
    _enabled = ctrl.enabled
    setattr(qt_app, _APP_CONTROLLER_ATTR, ctrl)

    _ensure_toggle_menu_item(ctrl)
    _hook_form_loaders()
    ctrl.install()

    # 菜单在插件加载前构建，但 macOS 的 Edit 菜单 10ms hack 会在事件循环启动后执行；
    # 延迟做 2 次单次全量扫描，绝不使用周期性 QTimer（避免 macOS 菜单栏异常）。
    def _deferred_scan(expected_ctrl=ctrl):
        if _get_active_controller() is expected_ctrl:
            expected_ctrl.translate_all()

    qt = _qt()
    try:
        if qt is not None:
            qt[0].QTimer.singleShot(500, _deferred_scan)
            qt[0].QTimer.singleShot(2000, _deferred_scan)
        else:
            ctrl.translate_all()
    except Exception as exc:
        _log_exc("schedule_deferred_scan", exc)
        ctrl.translate_all()


def __init_plugin__(app=None):
    qt = _qt()
    qt_app = _get_app()
    if qt is None or qt_app is None:
        # 无头命令行模式（如 pymol -c）直接静默跳过，不安装任何 GUI hook/定时器
        return

    # 若从非 GUI 线程调用（如脚本中 plugin_load），转发到主线程执行以保证 Qt 线程安全
    QtCore = qt[0]
    if QtCore.QThread.currentThread() != qt_app.thread():
        try:
            from pymol import cmd

            caller = getattr(cmd, "_call_in_gui_thread", None)
            if caller is not None:
                caller(_init_in_gui_thread)
                return
        except Exception as exc:
            _log_exc("dispatch_gui_thread", exc)
    _init_in_gui_thread()


# 模块首次导入时初始化日志与词典表
_configure_logger()
_refresh_translations(reload_module=False)
