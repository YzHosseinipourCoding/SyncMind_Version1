
import os
from PyQt5.QtWidgets import *
from PyQt5.QtCore import Qt, QPropertyAnimation, QEasingCurve, QSize, QTimer
from PyQt5.QtGui import QColor
import qtawesome as qta
from dashboard import *
from fatigue_monitor import FatigueMonitor
from user_config import ROLE_FEATURES
from utils import load_settings, save_settings, archive_old_data, get_suggested_theme

def log_error(msg):
    with open("error.log", "a", encoding="utf-8") as f:
        f.write(msg + "\n")

class CollapsibleSidebar(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setIconSize(QSize(40, 40))
        self.setSpacing(8)
        self.expanded = True
        self.full_texts = []
        self.setStyleSheet("""
            #Sidebar {
                background-color: #25253a;
                border: none;
                border-right: 1px solid #3a3a55;
            }
            #Sidebar::item {
                padding: 10px 12px;
                border-radius: 14px;
                margin: 4px 10px;
                color: #e0e0e0;
                font-size: 13px;
            }
            #Sidebar::item:selected {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #8b5cf6, stop:1 #a855f7);
                color: white;
            }
            #Sidebar::item:hover {
                background: #3a3a55;
            }
        """)

    def add_item(self, icon, text, user_data):
        item = QListWidgetItem(icon, text)
        item.setData(Qt.UserRole, user_data)
        self.full_texts.append((item, text))
        self.addItem(item)
        return item

    def set_expanded(self, expanded):
        self.expanded = expanded
        for item, full_text in self.full_texts:
            item.setText(full_text if expanded else "")

class RoleMenuButton(QPushButton):
    def __init__(self, current_role, roles_list, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self.roles_list = roles_list
        self.current_role = current_role
        self.setFixedSize(180, 40)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QPushButton {
                background: #3a3a55;
                border-radius: 20px;
                text-align: left;
                padding: 0 14px;
                color: #eee;
                font-size: 13px;
                font-weight: bold;
            }
            QPushButton:hover {
                background: #4a4a6a;
            }
        """)
        self.update_text()
        self.clicked.connect(self.show_menu)

    def update_text(self):
        if self.current_role == "home":
            display = "🏠 Home"
        else:
            display = ROLE_FEATURES.get(self.current_role, {}).get("display", self.current_role)
        self.setText(f"  🎭 {display}  ▼")

    def show_menu(self):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #2d2d3f;
                border: 1px solid #4a4a6a;
                border-radius: 12px;
                padding: 5px;
            }
            QMenu::item {
                padding: 8px 20px;
                color: #eee;
                border-radius: 8px;
            }
            QMenu::item:selected {
                background-color: #8b5cf6;
            }
        """)
        home_action = menu.addAction("🏠 Home")
        home_action.setData("home")
        menu.addSeparator()
        for role in self.roles_list:
            if role == "home":
                continue
            display = ROLE_FEATURES[role]["display"]
            action = menu.addAction(display)
            action.setData(role)
        menu.triggered.connect(self.on_role_selected)
        menu.exec_(self.mapToGlobal(self.rect().bottomLeft()))

    def on_role_selected(self, action):
        new_role = action.data()
        if new_role != self.current_role:
            self.current_role = new_role
            self.update_text()
            self.main_window.switch_role(new_role)

class MainWindow(QMainWindow):
    def __init__(self, username, roles, current_role="home"):
        super().__init__()
        log_error(f"MainWindow __init__ started for {username}")
        self.username = username
        self.roles = roles
        self.current_role = current_role
        self.setWindowTitle(f"Sync Mind - {username}")
        self.setGeometry(80, 80, 1400, 850)
        self.setMinimumSize(1100, 700)
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setStyleSheet("background-color: #1e1e2e;")

        screen = QApplication.primaryScreen().geometry()
        self.move((screen.width() - 1400) // 2, (screen.height() - 850) // 2)

        self.settings = load_settings()
        self.current_theme = self.settings.get("theme", "dark")
        self.monitor = FatigueMonitor()
        self.monitor.set_username(username)
        self.monitor.set_user_role("user", current_role if current_role != "home" else "normal")
        self.monitor.alert_enabled = self.settings.get("alert_sound_enabled", True)
        self.monitor.alert_type = self.settings.get("alert_sound_type", "beep1")
        self.monitor.EAR_THRESHOLD = self.settings.get("user_thresholds", {}).get("ear_threshold", 0.20)

        self.archive_timer = QTimer()
        self.archive_timer.timeout.connect(archive_old_data)
        self.archive_timer.start(12 * 3600 * 1000)

        self.central_widget = QWidget()
        self.central_widget.setObjectName("CentralWidget")
        self.setCentralWidget(self.central_widget)
        main_layout = QVBoxLayout(self.central_widget)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(0)

        self.create_title_bar()
        self.create_content_area()

        self.sidebar_animation = QPropertyAnimation(self.sidebar, b"maximumWidth")
        self.sidebar_animation.setDuration(300)
        self.sidebar_animation.setEasingCurve(QEasingCurve.InOutCubic)
        self.sidebar_expanded = True

        self.auto_theme_timer = QTimer()
        self.auto_theme_timer.timeout.connect(self.check_auto_theme)
        self.auto_theme_timer.start(60000)
        self.check_auto_theme()

        self.pages = {}
        self.camera_page = None
        self.load_pages_for_role(self.current_role)
        self.apply_theme()

        self.show()
        self.raise_()
        self.activateWindow()
        log_error("MainWindow shown")

    def create_title_bar(self):
        self.title_bar = QWidget()
        self.title_bar.setObjectName("TitleBar")
        title_layout = QHBoxLayout(self.title_bar)
        title_layout.setContentsMargins(20, 8, 20, 8)

        logo_label = QLabel()
        logo_label.setPixmap(qta.icon('fa5s.brain', color='#8b5cf6').pixmap(32, 32))
        logo_text = QLabel("Sync Mind")
        logo_text.setStyleSheet("font-size: 18px; font-weight: bold; color: #8b5cf6;")
        title_layout.addWidget(logo_label)
        title_layout.addWidget(logo_text)
        title_layout.addSpacing(20)

        self.menu_btn = QPushButton()
        self.menu_btn.setIcon(qta.icon('fa5s.bars', color='#ccc'))
        self.menu_btn.setFixedSize(40, 40)
        self.menu_btn.setCursor(Qt.PointingHandCursor)
        self.menu_btn.setStyleSheet("QPushButton { background: #3a3a55; border-radius: 10px; } QPushButton:hover { background: #4a4a6a; }")
        self.menu_btn.clicked.connect(self.toggle_sidebar)
        title_layout.addWidget(self.menu_btn)

        title_layout.addStretch()

        self.role_menu = RoleMenuButton(self.current_role, self.roles, self)
        title_layout.addWidget(self.role_menu)

        self.theme_btn = QPushButton()
        self.theme_btn.setFixedSize(40, 40)
        self.theme_btn.setCursor(Qt.PointingHandCursor)
        self.theme_btn.setStyleSheet("QPushButton { background: #3a3a55; border-radius: 10px; } QPushButton:hover { background: #4a4a6a; }")
        self.theme_btn.clicked.connect(self.toggle_theme)
        title_layout.addWidget(self.theme_btn)

        self.user_label = QLabel(f"👤 {self.username}")
        self.user_label.setStyleSheet("background: #3a3a55; padding: 6px 16px; border-radius: 40px; color: #ddd; font-size: 12px;")
        title_layout.addWidget(self.user_label)

        for icon, slot in [('fa5s.minus', self.showMinimized), ('fa5s.square', self.toggle_maximize), ('fa5s.times', self.close)]:
            btn = QPushButton()
            btn.setIcon(qta.icon(icon, color='#ccc'))
            btn.setFixedSize(40, 40)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet("QPushButton { background: #3a3a55; border-radius: 10px; } QPushButton:hover { background: #4a4a6a; }")
            if icon == 'fa5s.times':
                btn.setStyleSheet(btn.styleSheet() + "QPushButton:hover { background: #e11d48; }")
            btn.clicked.connect(slot)
            title_layout.addWidget(btn)

        main_layout = self.central_widget.layout()
        main_layout.addWidget(self.title_bar)

    def create_content_area(self):
        self.content_widget = QWidget()
        self.content_widget.setObjectName("ContentWidget")
        content_layout = QHBoxLayout(self.content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        self.sidebar = CollapsibleSidebar()
        self.sidebar.setMaximumWidth(280)
        self.sidebar.setMinimumWidth(90)
        self.sidebar.itemClicked.connect(self.on_sidebar_clicked)
        content_layout.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        self.stack.setStyleSheet("background: transparent;")
        content_layout.addWidget(self.stack, 1)

        main_layout = self.central_widget.layout()
        main_layout.addWidget(self.content_widget)

    def toggle_sidebar(self):
        target_width = 90 if self.sidebar_expanded else 280
        self.sidebar_animation.setEndValue(target_width)
        self.sidebar_animation.start()
        self.sidebar_expanded = not self.sidebar_expanded
        self.sidebar.set_expanded(self.sidebar_expanded)

    def toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def apply_theme(self):
        if self.current_theme == "dark":
            self.theme_btn.setIcon(qta.icon('fa5s.moon', color='#ffd93d'))
            self.central_widget.setStyleSheet("""
                #TitleBar {
                    background: #2d2d3f;
                    border-radius: 24px 24px 0 0;
                    border-bottom: 1px solid #3a3a55;
                }
                #ContentWidget {
                    background: #1e1e2e;
                    border-radius: 0 0 24px 24px;
                }
                QGroupBox {
                    border: 1px solid #3a3a55;
                    border-radius: 20px;
                    color: #eee;
                    background-color: #25253a;
                }
                QPushButton {
                    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #8b5cf6, stop:1 #a855f7);
                    border-radius: 12px;
                    padding: 8px 16px;
                    color: white;
                    font-weight: bold;
                }
                QLineEdit, QTextEdit, QListWidget, QTableWidget {
                    background: #1e1e2e;
                    border: 1px solid #3a3a55;
                    border-radius: 16px;
                    padding: 10px;
                    color: #eee;
                }
                QScrollBar:vertical {
                    background: #25253a;
                    width: 8px;
                }
                QScrollBar::handle:vertical {
                    background: #8b5cf6;
                    border-radius: 4px;
                }
            """)
        else:
            self.theme_btn.setIcon(qta.icon('fa5s.sun', color='#f39c12'))
            self.central_widget.setStyleSheet("""
                #TitleBar {
                    background: #f0f0f5;
                    border-radius: 24px 24px 0 0;
                    border-bottom: 1px solid #ddd;
                }
                #ContentWidget {
                    background: #ffffff;
                    border-radius: 0 0 24px 24px;
                }
                QGroupBox {
                    border: 1px solid #ddd;
                    border-radius: 20px;
                    color: #333;
                    background-color: #f9f9ff;
                }
                QPushButton {
                    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #8b5cf6, stop:1 #a855f7);
                    color: white;
                }
                QLineEdit, QTextEdit, QListWidget, QTableWidget {
                    background: white;
                    border: 1px solid #ccc;
                    border-radius: 16px;
                    color: #333;
                }
                QScrollBar:vertical {
                    background: #e0e0e0;
                    width: 8px;
                }
                QScrollBar::handle:vertical {
                    background: #8b5cf6;
                    border-radius: 4px;
                }
            """)

    def check_auto_theme(self):
        if self.settings.get("auto_theme", True):
            suggested = get_suggested_theme()
            if suggested != self.current_theme:
                self.current_theme = suggested
                self.apply_theme()
                self.settings["theme"] = self.current_theme
                save_settings(self.settings)

    def toggle_theme(self):
        self.current_theme = "light" if self.current_theme == "dark" else "dark"
        self.settings["theme"] = self.current_theme
        save_settings(self.settings)
        self.apply_theme()

    def load_pages_for_role(self, role):
        self.sidebar.clear()
        self.sidebar.full_texts.clear()

        if role == "home":
            items = ["dashboard", "settings"]
        else:
            features = ROLE_FEATURES.get(role, {})
            items = features.get("sidebar_items", [])

        icon_map = {
            "camera": qta.icon('fa5s.video'),
            "stats": qta.icon('fa5s.chart-line'),
            "videos": qta.icon('fa5s.film'),
            "my_videos": qta.icon('fa5s.user-circle'),
            "advice": qta.icon('fa5s.lightbulb'),
            "classes": qta.icon('fa5s.chalkboard-teacher'),
            "exams": qta.icon('fa5s.pen-alt'),
            "exam_join": qta.icon('fa5s.user-graduate'),
            "class_join": qta.icon('fa5s.users'),
            "employees": qta.icon('fa5s.briefcase'),
            "dashboard": qta.icon('fa5s.tachometer-alt'),
            "reports": qta.icon('fa5s.file-alt'),
            "schedule": qta.icon('fa5s.calendar-alt'),
            "focus_mode": qta.icon('fa5s.lock'),
            "settings": qta.icon('fa5s.cog'),
        }
        display_names = {
            "camera": "Live Camera",
            "stats": "Focus Stats",
            "videos": "Videos",
            "my_videos": "My Videos",
            "advice": "Smart Advice",
            "classes": "Classes",
            "exams": "Exams",
            "exam_join": "Join Exam",
            "class_join": "Join Class",
            "employees": "Employees",
            "dashboard": "Dashboard",
            "reports": "Reports",
            "schedule": "Work Schedule",
            "focus_mode": "Focus Mode",
            "settings": "Settings"
        }

        for key in items:
            icon = icon_map.get(key, qta.icon('fa5s.circle'))
            text = display_names.get(key, key)
            self.sidebar.add_item(icon, text, f"page_{key}")

        logout_item = QListWidgetItem(qta.icon('fa5s.sign-out-alt', color='#f87171'), "  Logout")
        logout_item.setData(Qt.UserRole, "logout")
        logout_item.setForeground(QColor(248, 113, 113))
        self.sidebar.addItem(logout_item)

        self.pages.clear()
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.deleteLater()

        if "dashboard" in items:
            if role == "teacher":
                self.pages["dashboard"] = TeacherDashboardPage(self.username, self.monitor)
            elif role == "manager":
                self.pages["dashboard"] = ManagerDashboardPage(self.username, self.monitor)
            else:
                self.pages["dashboard"] = DashboardPage(self.username, self.roles, self.monitor)
            self.stack.addWidget(self.pages["dashboard"])

        if "camera" in items:
            self.pages["camera"] = CameraPage(self.monitor, role, self.settings.get("camera_source", 0))
            self.stack.addWidget(self.pages["camera"])
            self.camera_page = self.pages["camera"]

        if "stats" in items:
            self.pages["stats"] = StatsPage(self.monitor)
            self.stack.addWidget(self.pages["stats"])

        if "videos" in items or "my_videos" in items:
            self.pages["videos"] = VideosPage(self.username, role)
            self.stack.addWidget(self.pages["videos"])

        if "advice" in items:
            self.pages["advice"] = AdvicePage(self.monitor, role, self)
            self.stack.addWidget(self.pages["advice"])

        if "classes" in items:
            self.pages["classes"] = ClassesPage(self.username, role)
            self.stack.addWidget(self.pages["classes"])

        if "exams" in items:
            self.pages["exams"] = ExamsPage(self.username, role)
            self.stack.addWidget(self.pages["exams"])

        if "exam_join" in items:
            self.pages["exam_join"] = ExamJoinPage(self.username, self.monitor)
            self.stack.addWidget(self.pages["exam_join"])

        if "class_join" in items:
            self.pages["class_join"] = ClassJoinPage(self.username)
            self.stack.addWidget(self.pages["class_join"])

        if "employees" in items:
            self.pages["employees"] = EmployeesPage(self.username, self.monitor)
            self.stack.addWidget(self.pages["employees"])

        if "reports" in items:
            self.pages["reports"] = ReportsPage(self.username, role, self.monitor)
            self.stack.addWidget(self.pages["reports"])

        if "schedule" in items:
            self.pages["schedule"] = WorkSchedulePage(self.username)
            self.stack.addWidget(self.pages["schedule"])

        if "focus_mode" in items:
            self.pages["focus_mode"] = FocusModePage(self.monitor, self)
            self.stack.addWidget(self.pages["focus_mode"])

        if "settings" in items:
            self.pages["settings"] = SettingsPage(self.monitor, self)
            self.stack.addWidget(self.pages["settings"])

        log_error(f"Pages loaded for role {role}: {list(self.pages.keys())}")

        if self.sidebar.count() > 0:
            first_item = self.sidebar.item(0)
            if first_item and first_item.data(Qt.UserRole):
                self.on_sidebar_clicked(first_item)

    def on_sidebar_clicked(self, item):
        data = item.data(Qt.UserRole)
        log_error(f"Sidebar clicked: data={data}")
        if data == "logout":
            self.logout()
        elif data and data.startswith("page_"):
            page_key = data[5:]
            if page_key in self.pages:
                if page_key == "camera" and hasattr(self.pages[page_key], 'start_camera_if_needed'):
                    self.pages[page_key].start_camera_if_needed()
                self.stack.setCurrentWidget(self.pages[page_key])
                log_error(f"Switched to page: {page_key}")
            else:
                log_error(f"Page not found: {page_key} (available: {list(self.pages.keys())})")

    def switch_role(self, new_role):
        if new_role == self.current_role:
            return
        if self.camera_page:
            self.camera_page.stop_camera()
            self.camera_page = None
        self.monitor.reset_metrics()
        self.current_role = new_role
        self.monitor.set_user_role("user", new_role)
        self.load_pages_for_role(new_role)
        self.role_menu.current_role = new_role
        self.role_menu.update_text()

    def logout(self):
        if self.camera_page:
            self.camera_page.stop_camera()
        self.close()
        from login import LoginWindow
        self.login = LoginWindow()
        self.login.show()

    def closeEvent(self, event):
        if self.camera_page:
            self.camera_page.stop_camera()
        event.accept()
