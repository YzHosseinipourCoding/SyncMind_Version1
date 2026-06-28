import traceback, re, bcrypt
from datetime import datetime
from PyQt5.QtWidgets import *
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QColor
import qtawesome as qta
from utils import (
    load_users, save_users, get_team_by_code, add_member_to_team,
    hash_password, verify_password
)
from database import get_user, create_user, user_exists

def log_error(msg):
    with open("error.log", "a", encoding="utf-8") as f:
        f.write(msg + "\n")

class LoginWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Sync Mind - Login")
        self.setFixedSize(640, 1100)
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setStyleSheet("background-color: #1e1e2e;")
        self.failed_attempts = {}
        self.lock_time = 10  # minutes
        self.init_ui()
        self.center_on_screen()
        self.show()
    
    def center_on_screen(self):
        screen = QApplication.primaryScreen().geometry()
        size = self.geometry()
        self.move((screen.width() - size.width()) // 2, (screen.height() - size.height()) // 2)
    
    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(30, 30, 30, 30)
        
        card = QFrame()
        card.setStyleSheet("""
            QFrame {
                background-color: #2d2d3f;
                border-radius: 32px;
                border: 1px solid #4a4a6a;
            }
        """)
        from PyQt5.QtWidgets import QGraphicsDropShadowEffect
        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(30)
        shadow.setColor(QColor(0,0,0,150))
        shadow.setOffset(0, 10)
        card.setGraphicsEffect(shadow)
        
        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(24)
        card_layout.setContentsMargins(30, 40, 30, 40)
        
        logo_label = QLabel()
        logo_label.setPixmap(qta.icon('fa5s.brain', color='#8b5cf6').pixmap(64, 64))
        logo_label.setAlignment(Qt.AlignCenter)
        card_layout.addWidget(logo_label)
        
        title = QLabel("Sync Mind")
        title.setFont(QFont("Segoe UI", 28, QFont.Bold))
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("color: #8b5cf6;")
        card_layout.addWidget(title)
        
        subtitle = QLabel("Focus & Fatigue Monitor")
        subtitle.setAlignment(Qt.AlignCenter)
        subtitle.setStyleSheet("color: #ccc; font-size: 13px;")
        card_layout.addWidget(subtitle)
        card_layout.addSpacing(20)
        
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("""
            QTabWidget::pane { border: none; background: transparent; }
            QTabBar::tab {
                background: #3a3a55;
                color: #ddd;
                padding: 10px 30px;
                font-size: 13px;
                border-radius: 40px;
                margin: 0 8px;
            }
            QTabBar::tab:selected {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #8b5cf6, stop:1 #a855f7);
                color: white;
            }
        """)
        
        # Login tab
        self.login_tab = QWidget()
        login_layout = QVBoxLayout(self.login_tab)
        login_layout.setSpacing(20)
        self.login_user = QLineEdit()
        self.login_user.setPlaceholderText("Username")
        self.login_pass = QLineEdit()
        self.login_pass.setPlaceholderText("Password")
        self.login_pass.setEchoMode(QLineEdit.Password)
        for w in (self.login_user, self.login_pass):
            w.setStyleSheet("""
                QLineEdit {
                    background: #1e1e2e;
                    border: 1px solid #4a4a6a;
                    border-radius: 16px;
                    padding: 14px;
                    color: #fff;
                    font-size: 13px;
                }
                QLineEdit:focus { border-color: #8b5cf6; }
            """)
        login_btn = QPushButton("Login")
        login_btn.setCursor(Qt.PointingHandCursor)
        login_btn.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #8b5cf6, stop:1 #a855f7);
                border-radius: 40px;
                padding: 14px;
                font-size: 14px;
                font-weight: bold;
                color: white;
                border: none;
            }
            QPushButton:hover { background: qlineargradient(stop:0 #7c3aed, stop:1 #9333ea); }
        """)
        login_btn.clicked.connect(self.do_login)
        login_layout.addWidget(self.login_user)
        login_layout.addWidget(self.login_pass)
        login_layout.addWidget(login_btn)
        login_layout.addStretch()
        self.login_tab.setLayout(login_layout)
        
        # Register tab
        self.register_tab = QWidget()
        reg_layout = QVBoxLayout(self.register_tab)
        reg_layout.setSpacing(20)
        
        self.reg_user = QLineEdit()
        self.reg_user.setPlaceholderText("Username")
        self.reg_pass = QLineEdit()
        self.reg_pass.setPlaceholderText("Password")
        self.reg_pass.setEchoMode(QLineEdit.Password)
        for w in (self.reg_user, self.reg_pass):
            w.setStyleSheet(self.login_user.styleSheet())
        
        roles_group = QGroupBox("Select your roles (you can choose multiple)")
        roles_group.setStyleSheet("""
            QGroupBox {
                color: #eee;
                border: 1px solid #4a4a6a;
                border-radius: 20px;
                margin-top: 16px;
                font-size: 14px;
                background-color: #25253a;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 16px;
                padding: 0 10px;
                font-weight: bold;
            }
        """)
        
        self.roles_list_widget = QListWidget()
        self.roles_list_widget.setSelectionMode(QAbstractItemView.MultiSelection)
        self.roles_list_widget.setFixedHeight(600)
        self.roles_list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.roles_list_widget.setStyleSheet("""
            QListWidget {
                background-color: #1e1e2e;
                border: 1px solid #4a4a6a;
                border-radius: 16px;
                padding: 8px;
                color: #e0e0e0;
                font-size: 14px;
            }
            QListWidget::item {
                padding: 8px 12px;
                border-radius: 8px;
            }
            QListWidget::item:selected {
                background-color: #8b5cf6;
                color: white;
            }
            QListWidget::item:hover {
                background-color: #3a3a55;
            }
        """)
        
        role_items = [
            "Normal User",
            "Driver",
            "Desk Employee",
            "Student (Class)",
            "Student (Exam)",
            "Teacher",
            "Manager"
        ]
        for role in role_items:
            item = QListWidgetItem(role)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.roles_list_widget.addItem(item)
        
        group_layout = QVBoxLayout(roles_group)
        group_layout.addWidget(self.roles_list_widget)
        
        self.invite_code = QLineEdit()
        self.invite_code.setPlaceholderText("Team invitation code (optional)")
        self.invite_code.setStyleSheet(self.login_user.styleSheet())
        
        reg_btn = QPushButton("Register")
        reg_btn.setStyleSheet(login_btn.styleSheet())
        reg_btn.clicked.connect(self.do_register)
        
        reg_layout.addWidget(self.reg_user)
        reg_layout.addWidget(self.reg_pass)
        reg_layout.addWidget(roles_group)
        reg_layout.addWidget(self.invite_code)
        reg_layout.addWidget(reg_btn)
        reg_layout.addStretch()
        self.register_tab.setLayout(reg_layout)
        
        self.tabs.addTab(self.login_tab, "Login")
        self.tabs.addTab(self.register_tab, "Register")
        card_layout.addWidget(self.tabs)
        
        close_btn = QPushButton()
        close_btn.setIcon(qta.icon('fa5s.times', color='#aaa'))
        close_btn.setFixedSize(36, 36)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet("QPushButton { background: #3a3a55; border-radius: 18px; } QPushButton:hover { background: #e11d48; }")
        close_btn.clicked.connect(self.close)
        close_layout = QHBoxLayout()
        close_layout.addStretch()
        close_layout.addWidget(close_btn)
        card_layout.addLayout(close_layout)
        
        main_layout.addWidget(card)
    
    def is_user_locked(self, username):
        if username in self.failed_attempts:
            count, last_time = self.failed_attempts[username]
            if count >= 5 and (datetime.now() - last_time).seconds < self.lock_time * 60:
                return True
        return False
    
    def do_login(self):
        try:
            username = self.login_user.text().strip()
            password = self.login_pass.text().strip()
            
            if self.is_user_locked(username):
                QMessageBox.warning(self, "Locked", f"Too many attempts. Try again in {self.lock_time} minutes.")
                return
            
            user = get_user(username)
            if user and verify_password(password, user["password"]):
                # successful login
                self.failed_attempts.pop(username, None)
                roles = user["roles"]
                from main_window import MainWindow
                self.main = MainWindow(username, roles, "home")
                self.main.show()
                self.close()
                return
            
            # failed attempt
            if username not in self.failed_attempts:
                self.failed_attempts[username] = (1, datetime.now())
            else:
                count, _ = self.failed_attempts[username]
                self.failed_attempts[username] = (count+1, datetime.now())
            QMessageBox.warning(self, "Error", "Invalid username or password")
        except Exception as e:
            log_error(f"Login error: {traceback.format_exc()}")
            QMessageBox.critical(self, "Error", str(e))
    
    def do_register(self):
        try:
            username = self.reg_user.text().strip()
            password = self.reg_pass.text().strip()
            
            # Validation
            if not re.match(r"^[a-zA-Z0-9_]{4,20}$", username):
                QMessageBox.warning(self, "Invalid Username", "Username must be 4-20 characters (letters, numbers, underscore).")
                return
            if len(password) < 6:
                QMessageBox.warning(self, "Weak Password", "Password must be at least 6 characters.")
                return
            
            selected_roles = []
            role_map = {
                "Normal User": "normal",
                "Driver": "driver",
                "Desk Employee": "desk_employee",
                "Student (Class)": "student_class",
                "Student (Exam)": "student_exam",
                "Teacher": "teacher",
                "Manager": "manager"
            }
            for i in range(self.roles_list_widget.count()):
                item = self.roles_list_widget.item(i)
                if item.checkState() == Qt.Checked:
                    selected_roles.append(item.text())
            
            roles = [role_map[r] for r in selected_roles]

            # Teacher/Manager should be assigned by admin, not self-registered.
            if any(role in {"teacher", "manager"} for role in roles):
                QMessageBox.warning(
                    self,
                    "Restricted Role",
                    "Teacher and Manager accounts must be created by an administrator."
                )
                return

            team_code = self.invite_code.text().strip()
            if team_code:
                team_info = get_team_by_code(team_code)
                if not team_info:
                    QMessageBox.warning(self, "Invalid Code", "Team code not found")
                    return
                if "desk_employee" not in roles:
                    roles.append("desk_employee")
            if not roles:
                QMessageBox.warning(self, "Error", "Select at least one role")
                return
            if user_exists(username):
                QMessageBox.warning(self, "Error", "Username exists")
                return
            hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
            create_user(username, hashed, roles)
            if team_code:
                add_member_to_team(team_code, username)
            QMessageBox.information(self, "Success", "Registration successful. Please login.")
            self.tabs.setCurrentIndex(0)
        except Exception as e:
            log_error(f"Register error: {traceback.format_exc()}")
            QMessageBox.critical(self, "Error", str(e))