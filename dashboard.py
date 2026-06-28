import sys, os, cv2, numpy as np, time, json, csv, shutil, tempfile, psutil
from datetime import datetime, timedelta
from PyQt5.QtWidgets import *
from PyQt5.QtCore import QTimer, QThread, pyqtSignal, QDateTime, Qt, QTime
from PyQt5.QtGui import QImage, QPixmap, QPainter, QColor, QFont
import pyqtgraph as pg
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle
from reportlab.lib import colors
from cryptography.fernet import Fernet
import base64
import qtawesome as qta
import matplotlib.pyplot as plt
from fatigue_monitor import FatigueMonitor
from user_config import SAMPLING_CONFIG, ROLE_FEATURES
from utils import (load_classes, save_classes, generate_code, load_exams, save_exams,
                   load_work_schedules, save_work_schedules, load_settings, save_settings,
                   reset_all_data, archive_old_data, enable_site_filter, disable_site_filter,
                   load_users, save_users, generate_team_code, get_employees_of_manager,
                   add_member_to_team, get_team_by_code, save_work_schedule_from_csv)

# ========== رمزنگاری ویدیو ==========
class VideoEncryption:
    def __init__(self, key_path="data/video.key"):
        self.key_path = key_path
        if not os.path.exists(key_path):
            key = Fernet.generate_key()
            os.makedirs(os.path.dirname(key_path), exist_ok=True)
            with open(key_path, "wb") as f:
                f.write(key)
        else:
            with open(key_path, "rb") as f:
                key = f.read()
        self.cipher = Fernet(key)
    
    def encrypt_file(self, file_path):
        with open(file_path, 'rb') as f:
            data = f.read()
        encrypted = self.cipher.encrypt(data)
        enc_path = file_path + '.enc'
        with open(enc_path, 'wb') as f:
            f.write(encrypted)
        os.remove(file_path)
        return enc_path
    
    def decrypt_file(self, enc_path, output_path=None):
        with open(enc_path, 'rb') as f:
            encrypted = f.read()
        decrypted = self.cipher.decrypt(encrypted)
        if output_path is None:
            output_path = enc_path.replace('.enc', '')
        with open(output_path, 'wb') as f:
            f.write(decrypted)
        return output_path

# ========== گیج تمرکز ==========
class GaugeWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.value = 0
        self.setMinimumSize(180, 180)
    
    def setValue(self, val):
        self.value = max(0, min(100, val))
        self.update()
    
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        side = min(rect.width(), rect.height()) - 10
        painter.setViewport((rect.width()-side)//2, (rect.height()-side)//2, side, side)
        painter.setWindow(0, 0, 200, 200)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(50,50,50))
        painter.drawEllipse(10,10,180,180)
        span = int(360 * self.value / 100)
        painter.setBrush(QColor(0,120,215))
        painter.drawPie(10,10,180,180, 90*16, -span*16)
        painter.setBrush(QColor(30,30,30))
        painter.drawEllipse(30,30,140,140)
        painter.setPen(QColor(255,255,255))
        font = QFont("Segoe UI", 24, QFont.Bold)
        painter.setFont(font)
        painter.drawText(50, 115, 100, 50, Qt.AlignCenter, f"{self.value}%")
        painter.setPen(QColor(200,200,200))
        font.setPointSize(10)
        painter.setFont(font)
        painter.drawText(50, 155, 100, 30, Qt.AlignCenter, "Focus")

# ========== VideoThread ==========
class VideoThread(QThread):
    change_pixmap = pyqtSignal(np.ndarray, dict)
    def __init__(self, monitor, camera_source=0):
        super().__init__()
        self.monitor = monitor
        self.camera_source = camera_source
        self.running = False
        self.cap = None
    
    def start_camera(self):
        if self.running:
            return
        self.running = True
        if isinstance(self.camera_source, int):
            self.cap = cv2.VideoCapture(self.camera_source)
        else:
            self.cap = cv2.VideoCapture(self.camera_source)
        self.start()
    
    def stop_camera(self):
        self.running = False
        if self.cap:
            self.cap.release()
        self.wait()
    
    def run(self):
        while self.running:
            if self.cap and self.cap.isOpened():
                ret, frame = self.cap.read()
                if ret:
                    processed, metrics = self.monitor.analyze_frame(frame)
                    self.change_pixmap.emit(processed, metrics)
                else:
                    blank = np.zeros((480,640,3), dtype=np.uint8)
                    cv2.putText(blank, "No Camera Signal", (200,240), cv2.FONT_HERSHEY_SIMPLEX,1,(0,0,255),2)
                    self.change_pixmap.emit(blank, {})
            else:
                blank = np.zeros((480,640,3), dtype=np.uint8)
                cv2.putText(blank, "Camera not available", (200,240), cv2.FONT_HERSHEY_SIMPLEX,0.7,(200,200,200),2)
                self.change_pixmap.emit(blank, {})
            self.msleep(30)
        if self.cap:
            self.cap.release()

# ========== CameraPage ==========
class CameraPage(QWidget):
    def __init__(self, monitor, role, camera_source=0):
        super().__init__()
        self.monitor = monitor
        self.role = role
        self.camera_source = camera_source
        self.thread = None
        self.camera_enabled = True
        self.sampling_timer = None
        self.init_ui()
        self.apply_sampling()
    
    def init_ui(self):
        layout = QHBoxLayout(self)
        self.video_label = QLabel()
        self.video_label.setFixedSize(800, 600)
        self.video_label.setStyleSheet("border: 2px solid #0078d7; background: black;")
        layout.addWidget(self.video_label)
        self.status_text = QTextEdit()
        self.status_text.setReadOnly(True)
        self.status_text.setMaximumWidth(300)
        layout.addWidget(self.status_text)
    
    def start_camera_if_needed(self):
        if self.camera_enabled and (self.thread is None or not self.thread.isRunning()):
            if self.thread is None:
                self.thread = VideoThread(self.monitor, self.camera_source)
                self.thread.change_pixmap.connect(self.update_image)
            self.thread.start_camera()
    
    def stop_camera(self):
        if self.thread and self.thread.isRunning():
            self.thread.stop_camera()
            self.thread = None   # جلوگیری از استفاده مجدد
    
    def apply_sampling(self):
        features = ROLE_FEATURES.get(self.role, {})
        mode = features.get("mode", "sampling")
        if mode == "always_on":
            self.camera_enabled = True
            self.start_camera_if_needed()
            if self.sampling_timer:
                self.sampling_timer.stop()
        else:
            self.start_sampling()
    
    def start_sampling(self):
        self.camera_enabled = False
        self.stop_camera()
        def enable_cam():
            self.camera_enabled = True
            self.start_camera_if_needed()
            QTimer.singleShot(SAMPLING_CONFIG["duration_seconds"] * 1000, self.disable_cam)
        self.sampling_timer = QTimer()
        self.sampling_timer.timeout.connect(enable_cam)
        self.sampling_timer.start(SAMPLING_CONFIG["interval_minutes"] * 60 * 1000)
        enable_cam()
    
    def disable_cam(self):
        self.camera_enabled = False
        self.stop_camera()
        blank = np.zeros((480,640,3), dtype=np.uint8)
        cv2.putText(blank, "Camera OFF (Sampling)", (200,240), cv2.FONT_HERSHEY_SIMPLEX,0.7,(200,200,200),2)
        rgb = cv2.cvtColor(blank, cv2.COLOR_BGR2RGB)
        h,w,ch = rgb.shape
        img = QImage(rgb.data, w, h, ch*w, QImage.Format_RGB888)
        self.video_label.setPixmap(QPixmap.fromImage(img).scaled(self.video_label.size(), Qt.KeepAspectRatio))
        self.status_text.setPlainText("Camera OFF (Sampling)")
    
    def update_image(self, frame, metrics):
        if not self.camera_enabled:
            return
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h,w,ch = rgb.shape
        img = QImage(rgb.data, w, h, ch*w, QImage.Format_RGB888)
        self.video_label.setPixmap(QPixmap.fromImage(img).scaled(self.video_label.size(), Qt.KeepAspectRatio))
        status = metrics.get("status", "")
        perclos = metrics.get("perclos", 0)
        self.status_text.setPlainText(f"Status: {status}\nFatigue: {perclos:.2%}")

# ========== StatsPage (با دکمه خروجی نمودار و مقایسه دیروز) ==========
class StatsPage(QWidget):
    def __init__(self, monitor):
        super().__init__()
        self.monitor = monitor
        self.show_yesterday = False
        self.init_ui()
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_plot_from_logs)
        self.timer.start(5000)
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        self.plot = pg.PlotWidget()
        self.plot.setTitle("Fatigue Chart (PERCLOS)")
        self.plot.setLabel('left', 'Fatigue %')
        self.plot.setLabel('bottom', 'Time (seconds)')
        self.curve_today = self.plot.plot(pen=pg.mkPen(color=(255, 50, 50), width=3), symbol='o', symbolBrush=(255, 100, 100), name="Today")
        self.curve_yesterday = self.plot.plot(pen=pg.mkPen(color=(50, 150, 255), width=2, style=Qt.DashLine), name="Yesterday")
        self.plot.addLegend()
        layout.addWidget(self.plot)
        
        btn_toggle = QPushButton("Show Yesterday")
        btn_toggle.clicked.connect(self.toggle_yesterday)
        layout.addWidget(btn_toggle)
        
        btn_export = QPushButton("Export Chart as PNG")
        btn_export.clicked.connect(self.export_chart)
        layout.addWidget(btn_export)
    
    def toggle_yesterday(self):
        self.show_yesterday = not self.show_yesterday
        self.update_plot_from_logs()
    
    def export_chart(self):
        filename = f"reports/chart_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        os.makedirs("reports", exist_ok=True)
        self.plot.grab().save(filename)
        QMessageBox.information(self, "Success", f"Chart saved as {filename}")
    
    def update_plot_from_logs(self):
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv")]
        if not log_files:
            return
        latest = max(log_files, key=lambda x: os.path.getmtime(os.path.join("logs", x)))
        times = []
        perclos_vals = []
        try:
            with open(os.path.join("logs", latest), 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                next(reader)
                for row in reader:
                    try:
                        times.append(float(row[0]))
                        perclos_vals.append(float(row[6]) * 100)
                    except:
                        pass
            if times:
                self.curve_today.setData(times[-200:], perclos_vals[-200:])
        except:
            pass
        
        if self.show_yesterday:
            yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
            yesterday_files = [f for f in log_files if yesterday in f]
            if yesterday_files:
                yf = yesterday_files[0]
                y_times = []
                y_perclos = []
                with open(os.path.join("logs", yf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        try:
                            y_times.append(float(row[0]))
                            y_perclos.append(float(row[6]) * 100)
                        except:
                            pass
                if y_times:
                    self.curve_yesterday.setData(y_times[-200:], y_perclos[-200:])
                else:
                    self.curve_yesterday.clear()
            else:
                self.curve_yesterday.clear()
        else:
            self.curve_yesterday.clear()

# ========== VideosPage ==========
class VideosPage(QWidget):
    def __init__(self, username, role):
        super().__init__()
        self.username = username
        self.role = role
        self.init_ui()
        self.refresh_list()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(self.play_video)
        layout.addWidget(self.list)
        btn_send = QPushButton(qta.icon('fa5s.envelope', color='white'), " Send videos to supervisor")
        btn_send.clicked.connect(self.send_to_supervisor)
        layout.addWidget(btn_send)
        btn_refresh = QPushButton(qta.icon('fa5s.sync', color='white'), " Refresh")
        btn_refresh.clicked.connect(self.refresh_list)
        layout.addWidget(btn_refresh)
    
    def refresh_list(self):
        self.list.clear()
        if not os.path.exists("videos"):
            return
        for f in os.listdir("videos"):
            if not (f.endswith(".avi") or f.endswith(".enc")):
                continue
            if self.role == "teacher":
                if any(k in f.lower() for k in ["cheating", "student_exam", "student_class"]):
                    self.list.addItem(f)
            elif self.role == "manager":
                if "desk_employee" in f.lower():
                    self.list.addItem(f)
            else:
                if self.username in f or self.role in f:
                    self.list.addItem(f)
    
    def play_video(self, item):
        path = os.path.join("videos", item.text())
        if path.endswith(".enc"):
            crypto = VideoEncryption()
            decrypted = crypto.decrypt_file(path, "temp_decrypted.avi")
            os.startfile(decrypted)
            QTimer.singleShot(5000, lambda: os.remove(decrypted))
        else:
            os.startfile(path)
    
    def send_to_supervisor(self):
        os.makedirs("supervisor_videos", exist_ok=True)
        count = 0
        for i in range(self.list.count()):
            fname = self.list.item(i).text()
            src = os.path.join("videos", fname)
            dst = os.path.join("supervisor_videos", fname)
            shutil.copy(src, dst)
            count += 1
        QMessageBox.information(self, "Success", f"{count} video(s) copied to supervisor folder.")

# ========== AdvicePage اصلاح شده (با update_advice) ==========
class AdvicePage(QWidget):
    def __init__(self, monitor, role, parent=None):
        super().__init__(parent)
        self.monitor = monitor
        self.role = role
        self.init_ui()
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_advice)
        self.timer.start(30000)
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        self.label = QLabel("💡 Analyzing...")
        self.label.setWordWrap(True)
        self.label.setStyleSheet("font-size: 14pt; padding: 20px; background-color: #2a2a3a; border-radius: 10px; color: #eee;")
        layout.addWidget(self.label)
        
        # دکمه پیشنهاد تغییر برنامه کاری (فقط برای نقش‌های normal و desk_employee)
        if self.role in ["normal", "desk_employee"]:
            self.ai_schedule_btn = QPushButton(qta.icon('fa5s.robot', color='white'), " AI Suggest Schedule Change")
            self.ai_schedule_btn.clicked.connect(self.ai_suggest_schedule)
            layout.addWidget(self.ai_schedule_btn)
        
        layout.addStretch()
    
    def ai_suggest_schedule(self):
        suggestions = self.monitor.suggest_break_times()
        if not suggestions:
            QMessageBox.information(self, "AI Schedule", "Not enough data yet, or no working hours defined. Please add your work schedule first.")
            return
        msg = "Based on your fatigue patterns and your existing work schedule, AI suggests adding breaks at:\n\n"
        for start, end, desc in suggestions:
            msg += f"• {desc}\n"
        msg += "\nDo you want to add these breaks to your work schedule?"
        reply = QMessageBox.question(self, "AI Schedule Optimization", msg, QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            from utils import load_work_schedules, save_work_schedules
            schedules = load_work_schedules()
            user_schedule = schedules.get(self.monitor.username, [])
            for start, end, desc in suggestions:
                start_str = f"{start:02d}:00"
                end_str = f"{end:02d}:00"
                user_schedule.append({"start": start_str, "end": end_str, "title": "AI Recommended Break"})
            schedules[self.monitor.username] = user_schedule
            save_work_schedules(schedules)
            QMessageBox.information(self, "AI Schedule", "Breaks added to your work schedule. Please check 'Work Schedule' page.")
    
    def update_advice(self):
        hist = self.monitor.metrics_history[-100:]
        prediction = self.monitor.predict_fatigue_today()
        pred_text = ""
        if prediction and self.role in ["normal", "desk_employee", "driver"]:
            from datetime import datetime
            now_hour = datetime.now().hour
            upcoming = [(h, p) for h, p in prediction.items() if h > now_hour]
            if upcoming:
                next_hour, fatig = min(upcoming, key=lambda x: x[0])
                if fatig > 0.25:
                    pred_text = f" 🔮 Prediction: You may feel tired around {next_hour}:00. Take a break at {next_hour-1}:45."
                elif fatig > 0.15:
                    pred_text = f" 🔮 Prediction: Slight fatigue expected around {next_hour}:00. A short rest could help."
        if len(hist) < 5:
            self.label.setText("💡 Collecting sufficient data..." + pred_text)
            return
        avg_perclos = sum(m['perclos'] for m in hist)/len(hist)
        if avg_perclos > 0.25:
            advice = "Severe fatigue! Take a 5-minute break and look away from the screen."
        elif avg_perclos > 0.15:
            advice = "You are slightly tired. Better take a 2-minute break or close your eyes."
        else:
            advice = "Your focus is good. Keep it up!"
        self.label.setText(f"💡 {advice}{pred_text}")

# ========== WorkSchedulePage ==========
class WorkSchedulePage(QWidget):
    def __init__(self, username):
        super().__init__()
        self.username = username
        self.init_ui()
        self.load_schedule()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        self.table = QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["Start", "End", "Activity"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        
        form_layout = QHBoxLayout()
        self.start_edit = QTimeEdit()
        self.start_edit.setTime(QTime(9,0))
        self.end_edit = QTimeEdit()
        self.end_edit.setTime(QTime(17,0))
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Title")
        btn_add = QPushButton(qta.icon('fa5s.plus', color='white'), " Add")
        btn_add.clicked.connect(self.add_item)
        form_layout.addWidget(QLabel("From:"))
        form_layout.addWidget(self.start_edit)
        form_layout.addWidget(QLabel("To:"))
        form_layout.addWidget(self.end_edit)
        form_layout.addWidget(self.title_edit)
        form_layout.addWidget(btn_add)
        layout.addLayout(form_layout)
        
        btn_remove = QPushButton(qta.icon('fa5s.trash', color='white'), " Remove selected")
        btn_remove.clicked.connect(self.remove_selected)
        layout.addWidget(btn_remove)
        
        btn_import_csv = QPushButton(qta.icon('fa5s.file-import', color='white'), " Import from CSV")
        btn_import_csv.clicked.connect(self.import_csv)
        layout.addWidget(btn_import_csv)
    
    def import_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import CSV", "", "CSV Files (*.csv)")
        if path:
            count = save_work_schedule_from_csv(self.username, path)
            self.load_schedule()
            QMessageBox.information(self, "Success", f"Imported {count} items from CSV.")
    
    def load_schedule(self):
        schedules = load_work_schedules()
        user_schedule = schedules.get(self.username, [])
        self.table.setRowCount(len(user_schedule))
        for row, item in enumerate(user_schedule):
            self.table.setItem(row, 0, QTableWidgetItem(item["start"]))
            self.table.setItem(row, 1, QTableWidgetItem(item["end"]))
            self.table.setItem(row, 2, QTableWidgetItem(item["title"]))
    
    def save_schedule(self):
        schedules = load_work_schedules()
        user_items = []
        for row in range(self.table.rowCount()):
            start = self.table.item(row,0).text()
            end = self.table.item(row,1).text()
            title = self.table.item(row,2).text()
            user_items.append({"start":start, "end":end, "title":title})
        schedules[self.username] = user_items
        save_work_schedules(schedules)
    
    def add_item(self):
        start = self.start_edit.time().toString("hh:mm")
        end = self.end_edit.time().toString("hh:mm")
        title = self.title_edit.text().strip()
        if not title:
            QMessageBox.warning(self,"Error","Please enter a title")
            return
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row,0,QTableWidgetItem(start))
        self.table.setItem(row,1,QTableWidgetItem(end))
        self.table.setItem(row,2,QTableWidgetItem(title))
        self.save_schedule()
        self.title_edit.clear()
    
    def remove_selected(self):
        rows = set()
        for item in self.table.selectedItems():
            rows.add(item.row())
        for row in sorted(rows, reverse=True):
            self.table.removeRow(row)
        self.save_schedule()

# ========== ClassesPage (خلاصه) ==========
class ClassesPage(QWidget):
    def __init__(self, username, role):
        super().__init__()
        self.username = username
        self.role = role
        self.init_ui()
        if role == "teacher":
            self.load_my_classes()
        else:
            self.load_join_class()
    
    def init_ui(self):
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll_widget = QWidget()
        self.layout = QVBoxLayout(self.scroll_widget)
        self.scroll.setWidget(self.scroll_widget)
        main_layout = QVBoxLayout(self)
        main_layout.addWidget(self.scroll)
    
    def load_my_classes(self):
        self.clear_layout()
        classes = load_classes()
        my_classes = {code: data for code, data in classes.items() if data.get("teacher") == self.username}
        if not my_classes:
            self.layout.addWidget(QLabel("You haven't created any classes yet."))
        else:
            for code, data in my_classes.items():
                group = QGroupBox(f"Class: {data['name']} (Code: {code})")
                vbox = QVBoxLayout()
                vbox.addWidget(QLabel(f"Number of students: {len(data.get('students', []))}"))
                btn_link = QPushButton(qta.icon('fa5s.link', color='white'), " Copy invite link")
                btn_link.clicked.connect(lambda _, c=code: self.copy_link(c))
                vbox.addWidget(btn_link)
                btn_end = QPushButton(qta.icon('fa5s.stop', color='white'), " End class")
                btn_end.clicked.connect(lambda _, c=code: self.end_class(c))
                vbox.addWidget(btn_end)
                btn_delete = QPushButton(qta.icon('fa5s.trash', color='white'), " Delete class")
                btn_delete.clicked.connect(lambda _, c=code: self.delete_class(c))
                vbox.addWidget(btn_delete)
                group.setLayout(vbox)
                self.layout.addWidget(group)
        btn_new = QPushButton(qta.icon('fa5s.plus-circle', color='white'), " Create new class")
        btn_new.clicked.connect(self.create_class)
        self.layout.addWidget(btn_new)
        self.layout.addStretch()
    
    def delete_class(self, code):
        reply = QMessageBox.question(self, "Delete class", "Are you sure you want to delete this class?", QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            classes = load_classes()
            if code in classes:
                del classes[code]
                save_classes(classes)
                self.load_my_classes()
                QMessageBox.information(self, "Success", "Class deleted.")
    
    def clear_layout(self):
        for i in reversed(range(self.layout.count())):
            w = self.layout.itemAt(i).widget()
            if w:
                w.deleteLater()
    
    def create_class(self):
        name, ok = QInputDialog.getText(self, "New class", "Class name:")
        if ok and name:
            code = generate_code()
            classes = load_classes()
            classes[code] = {"name": name, "teacher": self.username, "students": [], "active": True}
            save_classes(classes)
            QMessageBox.information(self, "Success", f"Class created with code {code}.\nLink: syncmind://join?class={code}")
            self.load_my_classes()
    
    def copy_link(self, code):
        clipboard = QApplication.clipboard()
        clipboard.setText(f"syncmind://join?class={code}")
        QMessageBox.information(self, "Link", "Invite link copied to clipboard.")
    
    def end_class(self, code):
        classes = load_classes()
        if code in classes:
            classes[code]["active"] = False
            save_classes(classes)
            QMessageBox.information(self, "Success", "Class ended.")
            self.load_my_classes()
    
    def load_join_class(self):
        self.clear_layout()
        self.layout.addWidget(QLabel("Enter class code to join:"))
        self.code_input = QLineEdit()
        self.layout.addWidget(self.code_input)
        btn = QPushButton(qta.icon('fa5s.users', color='white'), " Join class")
        btn.clicked.connect(self.join_class)
        self.layout.addWidget(btn)
        self.layout.addStretch()
    
    def join_class(self):
        code = self.code_input.text().strip()
        classes = load_classes()
        if code in classes:
            if not classes[code].get("active", True):
                QMessageBox.warning(self, "Error", "This class has ended.")
                return
            if self.username not in classes[code].get("students", []):
                classes[code].setdefault("students", []).append(self.username)
                save_classes(classes)
                QMessageBox.information(self, "Success", f"You joined class {classes[code]['name']}.")
            else:
                QMessageBox.information(self, "Info", "You are already a member of this class.")
        else:
            QMessageBox.warning(self, "Error", "Invalid class code.")

# ========== ExamsPage ==========
class ExamsPage(QWidget):
    def __init__(self, username, role):
        super().__init__()
        self.username = username
        self.role = role
        self.init_ui()
        self.load_my_exams()
    
    def init_ui(self):
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll_widget = QWidget()
        self.layout = QVBoxLayout(self.scroll_widget)
        self.scroll.setWidget(self.scroll_widget)
        main_layout = QVBoxLayout(self)
        main_layout.addWidget(self.scroll)
    
    def load_my_exams(self):
        self.clear_layout()
        exams = load_exams()
        my_exams = {code: data for code, data in exams.items() if data.get("teacher") == self.username}
        if not my_exams:
            self.layout.addWidget(QLabel("You haven't created any exams yet."))
        else:
            for code, data in my_exams.items():
                group = QGroupBox(f"Exam: {data['name']} (Code: {code})")
                vbox = QVBoxLayout()
                vbox.addWidget(QLabel(f"Duration: {data.get('duration', 30)} minutes"))
                vbox.addWidget(QLabel(f"Date: {data.get('date', 'Not specified')}"))
                vbox.addWidget(QLabel(f"Participants: {len(data.get('students', []))}"))
                btn_link = QPushButton(qta.icon('fa5s.link', color='white'), " Copy exam link")
                btn_link.clicked.connect(lambda _, c=code: self.copy_link(c))
                vbox.addWidget(btn_link)
                btn_end = QPushButton(qta.icon('fa5s.stop', color='white'), " End exam")
                btn_end.clicked.connect(lambda _, c=code: self.end_exam(c))
                vbox.addWidget(btn_end)
                btn_delete = QPushButton(qta.icon('fa5s.trash', color='white'), " Delete exam")
                btn_delete.clicked.connect(lambda _, c=code: self.delete_exam(c))
                vbox.addWidget(btn_delete)
                group.setLayout(vbox)
                self.layout.addWidget(group)
        btn_new = QPushButton(qta.icon('fa5s.plus-circle', color='white'), " Create new exam")
        btn_new.clicked.connect(self.create_exam)
        self.layout.addWidget(btn_new)
        self.layout.addStretch()
    
    def delete_exam(self, code):
        reply = QMessageBox.question(self, "Delete exam", "Are you sure you want to delete this exam?", QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            exams = load_exams()
            if code in exams:
                del exams[code]
                save_exams(exams)
                self.load_my_exams()
                QMessageBox.information(self, "Success", "Exam deleted.")
    
    def clear_layout(self):
        for i in reversed(range(self.layout.count())):
            w = self.layout.itemAt(i).widget()
            if w:
                w.deleteLater()
    
    def create_exam(self):
        name, ok = QInputDialog.getText(self, "New exam", "Exam name:")
        if ok and name:
            duration, ok2 = QInputDialog.getInt(self, "Duration", "Exam duration (minutes):", 30, 1, 180)
            date, ok3 = QInputDialog.getText(self, "Date", "Exam date (optional):")
            code = generate_code()
            exams = load_exams()
            exams[code] = {"name": name, "teacher": self.username, "duration": duration, "date": date if ok3 else "", "students": [], "active": True}
            save_exams(exams)
            QMessageBox.information(self, "Success", f"Exam created with code {code}.\nLink: syncmind://join?exam={code}")
            self.load_my_exams()
    
    def copy_link(self, code):
        clipboard = QApplication.clipboard()
        clipboard.setText(f"syncmind://join?exam={code}")
        QMessageBox.information(self, "Link", "Exam link copied to clipboard.")
    
    def end_exam(self, code):
        exams = load_exams()
        if code in exams:
            exams[code]["active"] = False
            save_exams(exams)
            QMessageBox.information(self, "Success", "Exam ended.")
            self.load_my_exams()

# ========== ExamJoinPage ==========
class ExamJoinPage(QWidget):
    def __init__(self, username, monitor):
        super().__init__()
        self.username = username
        self.monitor = monitor
        self.init_ui()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Enter exam code:"))
        self.code_input = QLineEdit()
        layout.addWidget(self.code_input)
        btn = QPushButton(qta.icon('fa5s.user-graduate', color='white'), " Take exam")
        btn.clicked.connect(self.join_exam)
        layout.addWidget(btn)
    
    def join_exam(self):
        code = self.code_input.text().strip()
        exams = load_exams()
        if code in exams:
            if not exams[code].get("active", True):
                QMessageBox.warning(self, "Error", "This exam has ended.")
                return
            exam = exams[code]
            if self.username not in exam.get("students", []):
                exam.setdefault("students", []).append(self.username)
                save_exams(exams)
            self.exam_window = ExamWindow(code, exam["duration"], exam["name"], self.monitor, self.username)
            self.exam_window.show()
        else:
            QMessageBox.warning(self, "Error", "Invalid exam code.")

class ExamWindow(QWidget):
    def __init__(self, code, duration_minutes, name, monitor, username):
        super().__init__()
        self.setWindowTitle(f"Exam: {name}")
        self.setGeometry(200, 200, 1000, 700)
        self.code = code
        self.duration = duration_minutes
        self.name = name
        self.monitor = monitor
        self.username = username
        self.remaining = duration_minutes * 60
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_timer)
        self.metrics_history = []
        self.init_ui()
        self.timer.start(1000)
        self.start_camera()
    
    def init_ui(self):
        main_layout = QHBoxLayout(self)
        left = QVBoxLayout()
        self.video_label = QLabel()
        self.video_label.setFixedSize(640, 480)
        self.video_label.setStyleSheet("border: 2px solid red; background: black;")
        left.addWidget(self.video_label)
        self.status_text = QTextEdit()
        self.status_text.setReadOnly(True)
        self.status_text.setMaximumHeight(100)
        left.addWidget(self.status_text)
        main_layout.addLayout(left, 2)
        
        right = QVBoxLayout()
        self.time_label = QLabel(f"Time left: {self.duration:02d}:00")
        self.time_label.setStyleSheet("font-size: 20pt; background: black; color: white; padding: 10px;")
        right.addWidget(self.time_label)
        
        self.plot = pg.PlotWidget()
        self.plot.setTitle("Your fatigue (PERCLOS)")
        self.plot.setLabel('left', 'Fatigue %')
        self.plot.setLabel('bottom', 'Time (s)')
        self.curve = self.plot.plot(pen=pg.mkPen(color=(255,50,50), width=3), symbol='o', symbolBrush=(255,100,100))
        right.addWidget(self.plot)
        
        btn_finish = QPushButton(qta.icon('fa5s.stop-circle', color='white'), " Finish exam")
        btn_finish.clicked.connect(self.finish)
        right.addWidget(btn_finish)
        main_layout.addLayout(right, 1)
        
        self.plot_timer = QTimer()
        self.plot_timer.timeout.connect(self.update_plot)
        self.plot_timer.start(2000)
    
    def start_camera(self):
        self.cap = cv2.VideoCapture(0)
        self.camera_timer = QTimer()
        self.camera_timer.timeout.connect(self.update_frame)
        self.camera_timer.start(30)
    
    def update_frame(self):
        ret, frame = self.cap.read()
        if ret:
            processed, metrics = self.monitor.analyze_frame(frame)
            rgb = cv2.cvtColor(processed, cv2.COLOR_BGR2RGB)
            h,w,ch = rgb.shape
            img = QImage(rgb.data, w, h, ch*w, QImage.Format_RGB888)
            self.video_label.setPixmap(QPixmap.fromImage(img).scaled(self.video_label.size(), Qt.KeepAspectRatio))
            status = metrics.get("status", "")
            perclos = metrics.get("perclos", 0)
            self.status_text.setPlainText(f"Status: {status}\nFatigue: {perclos:.2%}")
            self.metrics_history.append(metrics)
    
    def update_plot(self):
        if self.metrics_history:
            hist = self.metrics_history[-100:]
            x = range(len(hist))
            y = [m['perclos']*100 for m in hist]
            self.curve.setData(x, y)
    
    def update_timer(self):
        self.remaining -= 1
        mins = self.remaining // 60
        secs = self.remaining % 60
        self.time_label.setText(f"Time left: {mins:02d}:{secs:02d}")
        if self.remaining <= 0:
            self.timer.stop()
            self.finish()
    
    def finish(self):
        self.timer.stop()
        self.plot_timer.stop()
        self.camera_timer.stop()
        if hasattr(self, 'cap'):
            self.cap.release()
        QMessageBox.information(self, "Exam finished", "Time is up or you ended the exam.")
        self.close()

# ========== ClassJoinPage ==========
class ClassJoinPage(QWidget):
    def __init__(self, username):
        super().__init__()
        self.username = username
        self.init_ui()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Enter class code:"))
        self.code_input = QLineEdit()
        layout.addWidget(self.code_input)
        btn = QPushButton(qta.icon('fa5s.users', color='white'), " Join class")
        btn.clicked.connect(self.join_class)
        layout.addWidget(btn)
    
    def join_class(self):
        code = self.code_input.text().strip()
        classes = load_classes()
        if code in classes:
            if not classes[code].get("active", True):
                QMessageBox.warning(self, "Error", "This class has ended.")
                return
            if self.username not in classes[code].get("students", []):
                classes[code].setdefault("students", []).append(self.username)
                save_classes(classes)
                QMessageBox.information(self, "Success", f"You joined class {classes[code]['name']}.")
            else:
                QMessageBox.information(self, "Info", "You are already a member of this class.")
        else:
            QMessageBox.warning(self, "Error", "Invalid class code.")

# ========== EmployeesPage ==========
class EmployeesPage(QWidget):
    def __init__(self, username, monitor):
        super().__init__()
        self.username = username
        self.monitor = monitor
        self.init_ui()
        self.refresh_list()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        title = QLabel(f"Employee Management - {self.username}")
        title.setStyleSheet("font-size: 18pt; font-weight: bold;")
        layout.addWidget(title)
        
        self.team_code_label = QLabel("")
        self.team_code_label.setWordWrap(True)
        self.team_code_label.setStyleSheet("background-color: #3a6ea5; padding: 5px; border-radius: 5px;")
        layout.addWidget(self.team_code_label)
        
        btn_gen = QPushButton(qta.icon('fa5s.users', color='white'), " Generate Team Invitation Code")
        btn_gen.clicked.connect(self.generate_team_code)
        layout.addWidget(btn_gen)
        
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll_widget = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_widget)
        self.scroll.setWidget(self.scroll_widget)
        layout.addWidget(self.scroll)
        
        btn_refresh = QPushButton(qta.icon('fa5s.sync', color='white'), " Refresh")
        btn_refresh.clicked.connect(self.refresh_list)
        layout.addWidget(btn_refresh)
    
    def generate_team_code(self):
        code = generate_team_code(self.username)
        self.team_code_label.setText(f"Your Team Invitation Code: {code}\nShare this code with employees. They can register using this code and will be automatically added to your team.")
        QMessageBox.information(self, "Team Code", f"Code: {code}\nEmployees can use this code during registration to join your team.")
    
    def refresh_list(self):
        for i in reversed(range(self.scroll_layout.count())):
            w = self.scroll_layout.itemAt(i).widget()
            if w:
                w.deleteLater()
        
        employees = get_employees_of_manager(self.username)
        if not employees:
            self.scroll_layout.addWidget(QLabel("No employees yet. Generate a team code and share it."))
            return
        
        for emp in employees:
            avg_fatigue = self.get_employee_fatigue(emp)
            avg_focus = (1 - avg_fatigue) * 100
            group = QGroupBox(emp)
            vbox = QVBoxLayout()
            vbox.addWidget(QLabel(f"Avg Fatigue: {avg_fatigue:.1%}   |   Avg Focus: {avg_focus:.1f}%"))
            btn_detail = QPushButton("Show Details")
            btn_detail.clicked.connect(lambda _, e=emp: self.show_employee_details(e))
            vbox.addWidget(btn_detail)
            group.setLayout(vbox)
            self.scroll_layout.addWidget(group)
        self.scroll_layout.addStretch()
    
    def get_employee_fatigue(self, emp):
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv")]
        values = []
        for lf in log_files:
            if emp in lf or "desk_employee" in lf:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        try:
                            values.append(float(row[6]))
                        except:
                            pass
        if values:
            return sum(values[-100:]) / len(values[-100:])
        return 0.0
    
    def show_employee_details(self, emp):
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Fatigue Details - {emp}")
        dlg.resize(600, 400)
        layout = QVBoxLayout(dlg)
        plot = pg.PlotWidget()
        plot.setTitle(f"Fatigue Trend for {emp}")
        plot.setLabel('left', 'PERCLOS (%)')
        plot.setLabel('bottom', 'Time (seconds)')
        times, perclos_vals = [], []
        for lf in os.listdir("logs"):
            if lf.endswith(".csv") and emp in lf:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        try:
                            times.append(float(row[0]))
                            perclos_vals.append(float(row[6]) * 100)
                        except:
                            pass
        if times:
            plot.plot(times, perclos_vals, pen=pg.mkPen(color=(255,50,50), width=2))
        else:
            plot.addItem(pg.TextItem("No data available for this employee"))
        layout.addWidget(plot)
        dlg.exec_()

# ========== ManagerDashboardPage اصلاح شده (بدون call به predict_fatigue_today_for_user) ==========
class ManagerDashboardPage(QWidget):
    def __init__(self, username, monitor):
        super().__init__()
        self.username = username
        self.monitor = monitor
        self.init_ui()
        self.refresh_stats()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        title = QLabel(f"Manager Dashboard - {self.username}")
        title.setStyleSheet("font-size: 18pt; font-weight: bold; color: #4caf50;")
        layout.addWidget(title)
        
        self.stats_label = QLabel("Loading...")
        self.stats_label.setWordWrap(True)
        self.stats_label.setStyleSheet("background-color: #2a2a3a; padding: 10px; border-radius: 5px; color: #eee;")
        layout.addWidget(self.stats_label)
        
        btn_refresh = QPushButton(qta.icon('fa5s.sync', color='white'), " Refresh")
        btn_refresh.clicked.connect(self.refresh_stats)
        layout.addWidget(btn_refresh)
    
    def refresh_stats(self):
        employees = get_employees_of_manager(self.username)
        if not employees:
            self.stats_label.setText("No employees yet. Go to 'Employees' page to generate an invitation code.")
            return
        total_fatigue = 0.0
        for emp in employees:
            total_fatigue += self.get_employee_fatigue(emp)
        avg_fatigue = total_fatigue / len(employees)
        avg_focus = (1 - avg_fatigue) * 100
        self.stats_label.setText(f"Total Employees: {len(employees)}\nAverage Team Fatigue: {avg_fatigue:.1%}\nAverage Team Focus: {avg_focus:.1f}%")
    
    def get_employee_fatigue(self, emp):
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv")]
        values = []
        for lf in log_files:
            if emp in lf or "desk_employee" in lf:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        try:
                            values.append(float(row[6]))
                        except:
                            pass
        if values:
            return sum(values[-100:]) / len(values[-100:])
        return 0.0

# ========== TeacherDashboardPage ==========
class TeacherDashboardPage(QWidget):
    def __init__(self, username, monitor):
        super().__init__()
        self.username = username
        self.monitor = monitor
        self.init_ui()
        self.refresh_stats()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        title = QLabel(f"Teacher Dashboard - {self.username}")
        title.setStyleSheet("font-size: 18pt; font-weight: bold;")
        layout.addWidget(title)
        
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll_widget = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_widget)
        self.scroll.setWidget(self.scroll_widget)
        layout.addWidget(self.scroll)
        
        btn_refresh = QPushButton(qta.icon('fa5s.sync', color='white'), " Refresh")
        btn_refresh.clicked.connect(self.refresh_stats)
        layout.addWidget(btn_refresh)
    
    def refresh_stats(self):
        for i in reversed(range(self.scroll_layout.count())):
            w = self.scroll_layout.itemAt(i).widget()
            if w:
                w.deleteLater()
        
        classes = load_classes()
        exams = load_exams()
        my_classes = {c: data for c, data in classes.items() if data.get("teacher") == self.username}
        my_exams = {c: data for c, data in exams.items() if data.get("teacher") == self.username}
        
        students = set()
        for cls in my_classes.values():
            students.update(cls.get("students", []))
        for ex in my_exams.values():
            students.update(ex.get("students", []))
        
        if not students:
            self.scroll_layout.addWidget(QLabel("No students have joined your classes or exams yet."))
            return
        
        for student in students:
            avg_fatigue, cheat_count = self.get_student_stats(student)
            group = QGroupBox(student)
            vbox = QVBoxLayout()
            vbox.addWidget(QLabel(f"Avg fatigue: {avg_fatigue:.1%}"))
            vbox.addWidget(QLabel(f"Cheating count: {cheat_count}"))
            group.setLayout(vbox)
            self.scroll_layout.addWidget(group)
        self.scroll_layout.addStretch()
    
    def get_student_stats(self, student):
        avg_fatigue = 0.0
        cheat_count = 0
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv")]
        values = []
        for lf in log_files:
            if student in lf:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        try:
                            values.append(float(row[6]))
                        except:
                            pass
        if values:
            avg_fatigue = sum(values[-100:]) / len(values[-100:])
        if os.path.exists("cheating_log.txt"):
            with open("cheating_log.txt", 'r', encoding='utf-8') as f:
                cheat_count = sum(1 for line in f if student in line)
        return avg_fatigue, cheat_count

# ========== DashboardPage (خانه) ==========
class DashboardPage(QWidget):
    def __init__(self, username, roles, monitor):
        super().__init__()
        self.username = username
        self.roles = roles
        self.monitor = monitor
        self.init_ui()
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_gauge_from_logs)
        self.timer.start(5000)
        self.refresh_stats()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        title = QLabel(f"Dashboard - {self.username}")
        title.setStyleSheet("font-size: 18pt; font-weight: bold; color: #4caf50;")
        layout.addWidget(title)
        
        # گیج تمرکز
        self.gauge = GaugeWidget()
        layout.addWidget(self.gauge, alignment=Qt.AlignCenter)
        
        # تقویم تمرکز هفتگی (نمودار میله‌ای)
        weekly_group = QGroupBox("Weekly Focus Score")
        weekly_group.setStyleSheet("QGroupBox { color: #ccc; }")
        weekly_layout = QVBoxLayout()
        self.weekly_plot = pg.PlotWidget()
        self.weekly_plot.setLabel('left', 'Focus %')
        self.weekly_plot.setLabel('bottom', 'Day')
        self.weekly_plot.setXRange(-0.5, 6.5)
        self.weekly_bars = pg.BarGraphItem(x=[0,1,2,3,4,5,6], height=[0]*7, width=0.6, brush='g')
        self.weekly_plot.addItem(self.weekly_bars)
        weekly_layout.addWidget(self.weekly_plot)
        weekly_group.setLayout(weekly_layout)
        layout.addWidget(weekly_group)
        
        # آمار نقش‌ها (اسکرول)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll_widget = QWidget()
        self.stats_layout = QVBoxLayout(self.scroll_widget)
        self.scroll.setWidget(self.scroll_widget)
        layout.addWidget(self.scroll)
        
        self.cards = {}
        for role in self.roles:
            if role == "home": continue
            card = QGroupBox(ROLE_FEATURES[role]["display"])
            card.setStyleSheet("QGroupBox { color: #ddd; }")
            card_layout = QVBoxLayout()
            label = QLabel("Loading...")
            label.setStyleSheet("color: #fff;")
            card_layout.addWidget(label)
            card.setLayout(card_layout)
            self.stats_layout.addWidget(card)
            self.cards[role] = label
        self.stats_layout.addStretch()
        
        # آرشیو
        archive_group = QGroupBox("Archive (old data)")
        archive_group.setStyleSheet("QGroupBox { color: #ccc; }")
        archive_layout = QVBoxLayout()
        self.archive_list = QListWidget()
        self.archive_list.itemDoubleClicked.connect(self.open_archive_file)
        archive_layout.addWidget(self.archive_list)
        btn_refresh_archive = QPushButton(qta.icon('fa5s.sync', color='white'), " Refresh archive")
        btn_refresh_archive.clicked.connect(self.load_archive)
        archive_layout.addWidget(btn_refresh_archive)
        archive_group.setLayout(archive_layout)
        layout.addWidget(archive_group)
        
        btn_pdf = QPushButton(qta.icon('fa5s.file-pdf', color='white'), " Generate full report (PDF)")
        btn_pdf.clicked.connect(self.generate_full_report)
        layout.addWidget(btn_pdf)
        
        btn_reset = QPushButton(qta.icon('fa5s.trash-alt', color='white'), " Reset all data (admin password required)")
        btn_reset.clicked.connect(self.reset_data_with_password)
        layout.addWidget(btn_reset)
        
        self.advice_label = QLabel("💡 Advice: analyzing...")
        self.advice_label.setWordWrap(True)
        self.advice_label.setStyleSheet("background-color: #2a2a3a; padding: 10px; border-radius: 5px; color: #eee;")
        layout.addWidget(self.advice_label)
        
        self.load_archive()
        self.update_weekly_focus()
    
    def update_weekly_focus(self):
        """محاسبه میانگین تمرکز روزانه برای ۷ روز گذشته و نمایش به صورت میله‌ای"""
        focus_scores = [0]*7
        today = datetime.now().date()
        for i in range(7):
            day = today - timedelta(days=i)
            day_str = day.strftime("%Y-%m-%d")
            log_files = [f for f in os.listdir("logs") if f.endswith(".csv") and day_str in f]
            if not log_files:
                continue
            # میانگین PERCLOS از همه فایل‌های آن روز
            all_perclos = []
            for lf in log_files:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        try:
                            all_perclos.append(float(row[6]))
                        except:
                            pass
            if all_perclos:
                avg_perclos = sum(all_perclos) / len(all_perclos)
                focus_scores[6-i] = (1 - avg_perclos) * 100
        self.weekly_bars.setOpts(height=focus_scores, brush=pg.mkBrush(0, 200, 0, 150))
        # برچسب روزها
        days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        self.weekly_plot.getAxis('bottom').setTicks([[(i, days[i]) for i in range(7)]])
    
    def load_archive(self):
        self.archive_list.clear()
        if not os.path.exists("archive"):
            return
        for root, dirs, files in os.walk("archive"):
            for f in files:
                # فقط فایل‌هایی که نام کاربری در نامشان باشد نمایش بده
                if self.username in f:
                    rel_path = os.path.relpath(os.path.join(root, f), "archive")
                    self.archive_list.addItem(rel_path)
    
    def open_archive_file(self, item):
        rel_path = item.text()
        full_path = os.path.join("archive", rel_path)
        if full_path.endswith(".csv"):
            os.startfile(full_path)
        elif full_path.endswith(".avi") or full_path.endswith(".enc"):
            if full_path.endswith(".enc"):
                crypto = VideoEncryption()
                decrypted = crypto.decrypt_file(full_path, "temp_decrypted.avi")
                os.startfile(decrypted)
                QTimer.singleShot(5000, lambda: os.remove(decrypted))
            else:
                os.startfile(full_path)
    
    def update_gauge_from_logs(self):
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv") and self.username in f]
        if not log_files:
            self.gauge.setValue(0)
            return
        latest = max(log_files, key=lambda x: os.path.getmtime(os.path.join("logs", x)))
        values = []
        try:
            with open(os.path.join("logs", latest), 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                next(reader)
                for row in reader:
                    try:
                        values.append(float(row[6]))
                    except:
                        pass
            if values:
                avg_perclos = sum(values[-50:]) / len(values[-50:])
                focus = (1 - avg_perclos) * 100
                self.gauge.setValue(max(0, min(100, focus)))
            else:
                self.gauge.setValue(0)
        except:
            self.gauge.setValue(0)
    def get_user_avg_fatigue(self, role):
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv") and self.username in f]
        if not log_files:
            return 0.0
        all_vals = []
        for lf in log_files:
            try:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader, None)
                    for row in reader:
                        if len(row) > 6:
                            try:
                                all_vals.append(float(row[6]))
                            except:
                                pass
            except:
                pass
        if all_vals:
            recent = all_vals[-100:] if len(all_vals) > 100 else all_vals
            return sum(recent) / len(recent)
        return 0.0
    
    def get_supervised_stats(self, supervisor_role):
        if supervisor_role == "teacher":
            monitored_roles = ["student_exam", "student_class"]
        else:
            monitored_roles = ["desk_employee"]
        total_fatigue = 0.0
        count = 0
        total_cheats = 0
        for lf in os.listdir("logs"):
            if not lf.endswith(".csv"):
                continue
            if any(role in lf for role in monitored_roles):
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    vals = []
                    for row in reader:
                        try:
                            vals.append(float(row[6]))
                        except:
                            pass
                    if vals:
                        total_fatigue += sum(vals[-50:]) / len(vals[-50:])
                        count += 1
        if os.path.exists("cheating_log.txt"):
            with open("cheating_log.txt", 'r', encoding='utf-8') as f:
                total_cheats = sum(1 for _ in f)
        avg_fatigue = total_fatigue / count if count else 0.0
        return avg_fatigue, total_cheats
    def refresh_stats(self):
        for role in self.roles:
            if role == "home":
                continue
            if role in ["teacher", "manager"]:
                avg_fatigue, total_cheats = self.get_supervised_stats(role)
                if role in self.cards:
                    self.cards[role].setText(f"Avg fatigue: {avg_fatigue:.1%}\nViolations: {total_cheats}")
            else:
                avg_fatigue = self.get_user_avg_fatigue(role)
                if role in self.cards:
                    self.cards[role].setText(f"Avg fatigue: {avg_fatigue:.1%}")
        self.update_global_advice()
        self.update_weekly_focus()
    
    def update_global_advice(self):
        total = 0.0
        count = 0
        for role in self.roles:
            if role in ["teacher", "manager", "home"]: continue
            avg = self.get_user_avg_fatigue(role)
            if avg > 0:
                total += avg
                count += 1
        if count > 0:
            overall = total / count
            if overall > 0.25:
                advice = "Your overall fatigue is high. Take a long break."
            elif overall > 0.15:
                advice = "Moderate fatigue. Close your eyes for a few minutes."
            else:
                advice = "Your overall focus is good. Keep it up!"
            self.advice_label.setText(f"💡 {advice}")
        else:
            self.advice_label.setText("💡 Collecting data...")
    
    def generate_full_report(self):
        filename = f"reports/full_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        os.makedirs("reports", exist_ok=True)
        c = canvas.Canvas(filename, pagesize=A4)
        width, height = A4
        c.drawString(100, height-50, f"Full Report - {self.username}")
        c.drawString(100, height-70, f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        y = height - 100
        for role in self.roles:
            if role == "home": continue
            if role in ["teacher", "manager"]:
                avg_fatigue, total_cheats = self.get_supervised_stats(role)
                text = f"Avg fatigue: {avg_fatigue:.1%} - Cheats: {total_cheats}"
            else:
                avg_fatigue = self.get_user_avg_fatigue(role)
                text = f"Avg fatigue: {avg_fatigue:.1%}"
            c.drawString(50, y, f"{ROLE_FEATURES[role]['display']}: {text}")
            y -= 30
        c.save()
        QMessageBox.information(self, "Success", f"Full report saved to {filename}")
    
    def reset_data_with_password(self):
        settings = load_settings()
        admin_pass = settings.get("admin_password", "admin123")
        pwd, ok = QInputDialog.getText(self, "Password required", "Enter admin password:", QLineEdit.Password)
        if ok and pwd == admin_pass:
            reset_all_data()
            QMessageBox.information(self, "Done", "All data has been reset.")
            self.refresh_stats()
            self.load_archive()
        else:
            QMessageBox.warning(self, "Error", "Incorrect password")

# ========== ReportsPage ==========
class ReportsPage(QWidget):
    def __init__(self, username, role, monitor):
        super().__init__()
        self.username = username
        self.role = role
        self.monitor = monitor
        self.init_ui()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        if self.role == "teacher":
            btn = QPushButton(qta.icon('fa5s.chart-bar', color='white'), " Generate student report (PDF)")
            btn.clicked.connect(self.generate_student_report)
            layout.addWidget(btn)
        else:
            self.settings = load_settings()
            default_fmt = self.settings.get("default_report_format", "pdf").upper()
            self.main_btn = QPushButton(qta.icon('fa5s.file-alt', color='white'), f" Generate {default_fmt} report")
            self.main_btn.clicked.connect(self.generate_default_report)
            layout.addWidget(self.main_btn)
            
            btn_pdf = QPushButton(qta.icon('fa5s.file-pdf', color='white'), " PDF")
            btn_pdf.clicked.connect(lambda: self.generate_self_report("pdf"))
            layout.addWidget(btn_pdf)
            btn_excel = QPushButton(qta.icon('fa5s.file-excel', color='white'), " Excel")
            btn_excel.clicked.connect(self.export_to_excel)
            layout.addWidget(btn_excel)
            btn_json = QPushButton(qta.icon('fa5s.file-code', color='white'), " JSON")
            btn_json.clicked.connect(self.export_to_json)
            layout.addWidget(btn_json)
            
            # AI Report button
            btn_ai = QPushButton(qta.icon('fa5s.robot', color='white'), " AI Report")
            btn_ai.clicked.connect(self.generate_ai_report)
            layout.addWidget(btn_ai)
        
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        layout.addWidget(self.text)
    
    def generate_ai_report(self):
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv")]
        if not log_files:
            QMessageBox.warning(self, "Error", "No data found")
            return
        all_perclos = []
        for lf in log_files:
            if self.username in lf:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        try:
                            all_perclos.append(float(row[6]))
                        except:
                            pass
        if not all_perclos:
            QMessageBox.warning(self, "Error", "No data for user")
            return
        avg_perclos = sum(all_perclos) / len(all_perclos)
        avg_focus = (1 - avg_perclos) * 100
        if avg_focus > 80:
            insight = "Excellent focus level. Keep up the good habits."
        elif avg_focus > 60:
            insight = "Good focus level. Short breaks may help improve further."
        else:
            insight = "Poor focus level. Consider taking regular breaks and adjusting your workspace."
        filename = f"reports/ai_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        os.makedirs("reports", exist_ok=True)
        c = canvas.Canvas(filename, pagesize=A4)
        width, height = A4
        c.drawString(50, height-50, f"AI Insight Report for {self.username}")
        c.drawString(50, height-80, f"Date: {datetime.now().strftime('%Y-%m-%d')}")
        c.drawString(50, height-110, f"Average Focus: {avg_focus:.1f}%")
        c.drawString(50, height-140, f"AI Suggestion: {insight}")
        c.save()
        self.text.append(f"AI Report saved: {filename}")
        QMessageBox.information(self, "AI Report", f"Report saved to {filename}")
    
    def generate_default_report(self):
        fmt = load_settings().get("default_report_format", "pdf")
        if fmt == "pdf":
            self.generate_self_report("pdf")
        elif fmt == "excel":
            self.export_to_excel()
        elif fmt == "json":
            self.export_to_json()
    
    def export_to_excel(self):
        try:
            import openpyxl
        except ImportError:
            QMessageBox.warning(self, "Error", "openpyxl not installed. Run 'pip install openpyxl'")
            return
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv")]
        if not log_files:
            QMessageBox.warning(self, "Error", "No data found")
            return
        all_data = []
        for lf in log_files:
            if self.username in lf or self.role in lf:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        all_data.append(row)
        if not all_data:
            QMessageBox.warning(self, "Error", "No data found for user")
            return
        all_data.sort(key=lambda x: float(x[0]))
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Fatigue Data"
        headers = ["Time (s)", "Status", "Gaze", "Head Pitch", "Head Yaw", "EAR", "PERCLOS", "Long Blinks", "Head Drop"]
        ws.append(headers)
        for row in all_data:
            ws.append(row)
        filename = f"reports/self_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        os.makedirs("reports", exist_ok=True)
        wb.save(filename)
        self.text.append(f"Excel saved: {filename}")
        QMessageBox.information(self, "Success", f"Excel report saved to {filename}")
    
    def export_to_json(self):
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv")]
        if not log_files:
            QMessageBox.warning(self, "Error", "No data found")
            return
        all_data = []
        for lf in log_files:
            if self.username in lf or self.role in lf:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    headers = next(reader)
                    for row in reader:
                        entry = {headers[i]: row[i] for i in range(len(row))}
                        all_data.append(entry)
        if not all_data:
            QMessageBox.warning(self, "Error", "No data found for user")
            return
        filename = f"reports/self_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        os.makedirs("reports", exist_ok=True)
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(all_data, f, indent=2, ensure_ascii=False)
        self.text.append(f"JSON saved: {filename}")
        QMessageBox.information(self, "Success", f"JSON report saved to {filename}")
    
    def generate_self_report(self, fmt="pdf"):
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv")]
        if not log_files:
            QMessageBox.warning(self, "Error", "No data found")
            return
        all_data = []
        for lf in log_files:
            if self.username in lf or self.role in lf:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        all_data.append(row)
        if not all_data:
            QMessageBox.warning(self, "Error", "No data found for user")
            return
        all_data.sort(key=lambda x: float(x[0]))
        filename = f"reports/self_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        os.makedirs("reports", exist_ok=True)
        
        c = canvas.Canvas(filename, pagesize=A4)
        width, height = A4
        c.drawString(100, height-50, f"Report: {self.username}")
        c.drawString(100, height-70, f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        
        data_table = [["Time (s)", "Status", "PERCLOS"]]
        for row in all_data[-30:]:
            data_table.append([row[0], row[1], row[6]])
        t = Table(data_table)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.grey),
            ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
            ('BOTTOMPADDING', (0,0), (-1,0), 8),
            ('BACKGROUND', (0,1), (-1,-1), colors.beige),
            ('GRID', (0,0), (-1,-1), 0.5, colors.lightgrey),
        ]))
        t.wrapOn(c, width-100, height-200)
        t.drawOn(c, 50, height-250)
        
        if len(all_data) > 5:
            plt.switch_backend('Agg')
            times = [float(row[0]) for row in all_data[-100:]]
            perclos_vals = [float(row[6]) for row in all_data[-100:]]
            plt.figure(figsize=(5, 2))
            plt.plot(times, perclos_vals, 'r-', linewidth=2)
            plt.xlabel('Time (s)')
            plt.ylabel('PERCLOS')
            plt.title('Fatigue Trend')
            plt.grid(True)
            temp_file = tempfile.NamedTemporaryFile(suffix='.png', delete=False)
            plt.savefig(temp_file.name, dpi=100)
            plt.close()
            c.drawImage(temp_file.name, 50, height-420, width=width-100, height=120)
            os.unlink(temp_file.name)
        
        c.save()
        self.text.append(f"PDF saved: {filename}")
        QMessageBox.information(self, "Success", f"Report saved to {filename}")
    
    def generate_student_report(self):
        classes = load_classes()
        exams = load_exams()
        my_classes = {c: data for c, data in classes.items() if data.get("teacher") == self.username}
        my_exams = {c: data for c, data in exams.items() if data.get("teacher") == self.username}
        students = set()
        for cls in my_classes.values():
            students.update(cls.get("students", []))
        for ex in my_exams.values():
            students.update(ex.get("students", []))
        filename = f"reports/students_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        os.makedirs("reports", exist_ok=True)
        c = canvas.Canvas(filename, pagesize=A4)
        width, height = A4
        c.drawString(100, height-50, f"Student Report - {self.username}")
        c.drawString(100, height-70, f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        y = height - 100
        if not students:
            c.drawString(100, y, "No students found.")
        else:
            c.drawString(100, y, f"Total students: {len(students)}")
            y -= 30
            for student in students:
                avg_fatigue, cheat_count = self.get_student_stats(student)
                c.drawString(100, y, f"{student}: Avg Fatigue {avg_fatigue:.1%} - Cheats {cheat_count}")
                y -= 25
        c.save()
        self.text.append(f"Student report saved: {filename}")
        QMessageBox.information(self, "Success", f"Report saved to {filename}")
    
    def get_student_stats(self, student):
        avg_fatigue = 0.0
        cheat_count = 0
        log_files = [f for f in os.listdir("logs") if f.endswith(".csv")]
        values = []
        for lf in log_files:
            if student in lf:
                with open(os.path.join("logs", lf), 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    next(reader)
                    for row in reader:
                        try:
                            values.append(float(row[6]))
                        except:
                            pass
        if values:
            avg_fatigue = sum(values[-100:]) / len(values[-100:])
        if os.path.exists("cheating_log.txt"):
            with open("cheating_log.txt", 'r', encoding='utf-8') as f:
                cheat_count = sum(1 for line in f if student in line)
        return avg_fatigue, cheat_count

# ========== FocusModePage ==========
class FocusModePage(QWidget):
    def __init__(self, monitor, parent=None):
        super().__init__(parent)
        self.monitor = monitor
        self.running = False
        self.settings = load_settings()
        self.blocked_apps = self.settings.get("focus_apps", [])
        self.monitor_thread = None
        self.init_ui()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        
        # بخش مسدودسازی برنامه‌ها
        group_apps = QGroupBox("Block Applications")
        group_apps.setStyleSheet("QGroupBox { font-weight: bold; }")
        apps_layout = QVBoxLayout()
        
        self.list = QListWidget()
        self.list.addItems(self.blocked_apps)
        apps_layout.addWidget(self.list)
        
        input_layout = QHBoxLayout()
        self.app_input = QLineEdit()
        self.app_input.setPlaceholderText("App name (e.g., Instagram.exe)")
        btn_add = QPushButton(qta.icon('fa5s.plus', color='white'), " Add")
        btn_add.clicked.connect(self.add_app)
        input_layout.addWidget(self.app_input)
        input_layout.addWidget(btn_add)
        apps_layout.addLayout(input_layout)
        
        btn_remove = QPushButton(qta.icon('fa5s.trash', color='white'), " Remove selected")
        btn_remove.clicked.connect(self.remove_app)
        apps_layout.addWidget(btn_remove)
        
        self.toggle_btn = QPushButton(qta.icon('fa5s.lock', color='white'), " Start Focus Mode")
        self.toggle_btn.clicked.connect(self.toggle_focus)
        apps_layout.addWidget(self.toggle_btn)
        
        group_apps.setLayout(apps_layout)
        layout.addWidget(group_apps)
        
        # بخش فیلتر سایت
        group_site = QGroupBox("Site Filter")
        group_site.setStyleSheet("QGroupBox { font-weight: bold; }")
        site_layout = QVBoxLayout()
        
        self.filter_check = QCheckBox("Enable site filter (block social media)")
        self.filter_check.setChecked(self.settings.get("site_filter_enabled", False))
        self.filter_check.stateChanged.connect(self.toggle_site_filter)
        site_layout.addWidget(self.filter_check)
        
        site_layout.addWidget(QLabel("Blocked domains:"))
        self.domains_list = QListWidget()
        self.domains_list.addItems(self.settings.get("blocked_domains", []))
        site_layout.addWidget(self.domains_list)
        
        domain_layout = QHBoxLayout()
        self.new_domain = QLineEdit()
        self.new_domain.setPlaceholderText("e.g., example.com")
        btn_add_domain = QPushButton(qta.icon('fa5s.plus', color='white'), " Add domain")
        btn_add_domain.clicked.connect(self.add_domain)
        domain_layout.addWidget(self.new_domain)
        domain_layout.addWidget(btn_add_domain)
        site_layout.addLayout(domain_layout)
        
        btn_remove_domain = QPushButton(qta.icon('fa5s.trash', color='white'), " Remove selected")
        btn_remove_domain.clicked.connect(self.remove_domain)
        site_layout.addWidget(btn_remove_domain)
        
        group_site.setLayout(site_layout)
        layout.addWidget(group_site)
        
        layout.addStretch()
    
    def add_app(self):
        app = self.app_input.text().strip()
        if app and app not in self.blocked_apps:
            self.blocked_apps.append(app)
            self.list.addItem(app)
            self.save_apps()
            self.app_input.clear()
    
    def remove_app(self):
        for item in self.list.selectedItems():
            self.blocked_apps.remove(item.text())
            self.list.takeItem(self.list.row(item))
        self.save_apps()
    
    def save_apps(self):
        self.settings["focus_apps"] = self.blocked_apps
        save_settings(self.settings)
    
    def add_domain(self):
        domain = self.new_domain.text().strip().lower()
        if not domain:
            return
        if " " in domain or domain.count(".") < 1:
            QMessageBox.warning(self, "Error", "Invalid domain")
            return
        blocked = self.settings.get("blocked_domains", [])
        if domain in blocked:
            QMessageBox.warning(self, "Duplicate", "Domain already added")
            return
        blocked.append(domain)
        self.settings["blocked_domains"] = blocked
        self.domains_list.addItem(domain)
        self.new_domain.clear()
        save_settings(self.settings)
        if self.filter_check.isChecked():
            ok, msg = enable_site_filter(blocked)
            if not ok:
                QMessageBox.warning(self, "Error", msg)
    
    def remove_domain(self):
        current = self.domains_list.currentItem()
        if not current:
            return
        domain = current.text()
        reply = QMessageBox.question(self, "Remove", f"Remove {domain}?", QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            blocked = self.settings.get("blocked_domains", [])
            if domain in blocked:
                blocked.remove(domain)
                self.settings["blocked_domains"] = blocked
                self.domains_list.takeItem(self.domains_list.row(current))
                save_settings(self.settings)
                if self.filter_check.isChecked():
                    ok, msg = enable_site_filter(blocked)
                    if not ok:
                        QMessageBox.warning(self, "Error", msg)
    
    def toggle_site_filter(self, state):
        blocked = self.settings.get("blocked_domains", [])
        if state == Qt.Checked:
            ok, msg = enable_site_filter(blocked)
            if ok:
                self.settings["site_filter_enabled"] = True
                save_settings(self.settings)
            QMessageBox.information(self, "Site filter", msg)
        else:
            ok, msg = disable_site_filter()
            if ok:
                self.settings["site_filter_enabled"] = False
                save_settings(self.settings)
            QMessageBox.information(self, "Site filter", msg)
    
    def toggle_focus(self):
        if not self.running:
            self.running = True
            self.toggle_btn.setIcon(qta.icon('fa5s.lock-open', color='white'))
            self.toggle_btn.setText(" Stop Focus Mode")
            self.monitor_thread = FocusMonitorThread(self.blocked_apps)
            self.monitor_thread.start()
            # فعال کردن خودکار فیلتر سایت
            if not self.filter_check.isChecked():
                self.filter_check.setChecked(True)
        else:
            self.running = False
            self.toggle_btn.setIcon(qta.icon('fa5s.lock', color='white'))
            self.toggle_btn.setText(" Start Focus Mode")
            if self.monitor_thread:
                self.monitor_thread.stop()

class FocusMonitorThread(QThread):
    def __init__(self, blocked_apps):
        super().__init__()
        self.blocked = blocked_apps
        self._running = True
    
    def run(self):
        while self._running:
            for proc in psutil.process_iter(['name']):
                try:
                    if proc.info['name'] in self.blocked:
                        proc.kill()
                except:
                    pass
            self.msleep(500)
    
    def stop(self):
        self._running = False
        self.wait()

# ========== SettingsPage ==========
class SettingsPage(QWidget):
    def __init__(self, monitor, parent=None):
        super().__init__(parent)
        self.monitor = monitor
        self.settings = load_settings()
        self.init_ui()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        form_layout = QFormLayout()
        
        self.pwd_edit = QLineEdit()
        self.pwd_edit.setText(self.settings.get("encryption_password", ""))
        self.pwd_edit.setEchoMode(QLineEdit.Password)
        self.pwd_edit.setToolTip("Password for encrypting recorded videos")
        form_layout.addRow("Video encryption password:", self.pwd_edit)
        
        self.ear_slider = QSlider(Qt.Horizontal)
        self.ear_slider.setRange(5, 30)
        current_ear = self.settings.get("user_thresholds", {}).get("ear_threshold", 0.20)
        self.ear_slider.setValue(int(current_ear * 100))
        self.ear_slider.setToolTip("Adjust fatigue detection sensitivity (lower = more sensitive)")
        form_layout.addRow("Fatigue sensitivity (EAR):", self.ear_slider)
        
        self.sound_check = QCheckBox("Enable alert sound")
        self.sound_check.setChecked(self.settings.get("alert_sound_enabled", True))
        self.sound_check.setToolTip("Play sound when fatigue is detected")
        form_layout.addRow(self.sound_check)
        
        self.sound_type = QComboBox()
        self.sound_type.addItems(["Beep 1 (Default)", "Beep 2 (Double)", "Beep 3 (Triple)", "Silent"])
        current_sound = self.settings.get("alert_sound_type", "beep1")
        if current_sound == "beep1":
            self.sound_type.setCurrentIndex(0)
        elif current_sound == "beep2":
            self.sound_type.setCurrentIndex(1)
        elif current_sound == "beep3":
            self.sound_type.setCurrentIndex(2)
        else:
            self.sound_type.setCurrentIndex(3)
        self.sound_type.setToolTip("Choose alert sound type")
        form_layout.addRow("Alert sound type:", self.sound_type)
        
        self.custom_sound_check = QCheckBox("Use custom sound file (WAV)")
        self.custom_sound_check.setChecked(self.settings.get("custom_sound_enabled", False))
        self.custom_sound_check.toggled.connect(self.on_custom_sound_toggled)
        form_layout.addRow(self.custom_sound_check)
        
        self.sound_file_edit = QLineEdit()
        self.sound_file_edit.setText(self.settings.get("custom_sound_path", ""))
        self.sound_file_edit.setPlaceholderText("Path to WAV file")
        self.sound_file_edit.setEnabled(self.settings.get("custom_sound_enabled", False))
        btn_browse = QPushButton("Browse")
        btn_browse.clicked.connect(self.browse_sound_file)
        sound_layout = QHBoxLayout()
        sound_layout.addWidget(self.sound_file_edit)
        sound_layout.addWidget(btn_browse)
        form_layout.addRow("Custom sound file:", sound_layout)
        
        self.report_format = QComboBox()
        self.report_format.addItems(["PDF", "Excel", "JSON"])
        self.report_format.setCurrentText(self.settings.get("default_report_format", "pdf").upper())
        self.report_format.setToolTip("Default report format for quick export")
        form_layout.addRow("Default report format:", self.report_format)
        
        self.camera_source = QLineEdit()
        self.camera_source.setText(str(self.settings.get("camera_source", 0)))
        self.camera_source.setToolTip("Enter 0 for built-in, 1 for external, or IP camera URL (rtsp://...)")
        form_layout.addRow("Camera source:", self.camera_source)
        
        self.auto_theme_check = QCheckBox("Auto-switch theme (day/night)")
        self.auto_theme_check.setChecked(self.settings.get("auto_theme", True))
        self.auto_theme_check.setToolTip("Automatically change theme based on system time")
        form_layout.addRow(self.auto_theme_check)
        
        self.filter_check = QCheckBox("Enable site filter")
        self.filter_check.setChecked(self.settings.get("site_filter_enabled", False))
        self.filter_check.stateChanged.connect(self.toggle_site_filter)
        form_layout.addRow(self.filter_check)
        
        layout.addLayout(form_layout)
        
        group = QGroupBox("Blocked domains")
        group.setToolTip("Websites that will be blocked when site filter is active")
        group_layout = QVBoxLayout()
        self.domains_list = QListWidget()
        self.domains_list.addItems(self.settings.get("blocked_domains", []))
        group_layout.addWidget(self.domains_list)
        
        add_layout = QHBoxLayout()
        self.new_domain = QLineEdit()
        self.new_domain.setPlaceholderText("e.g., example.com")
        btn_add = QPushButton(qta.icon('fa5s.plus', color='white'), " Add domain")
        btn_add.clicked.connect(self.add_domain)
        add_layout.addWidget(self.new_domain)
        add_layout.addWidget(btn_add)
        group_layout.addLayout(add_layout)
        
        btn_remove = QPushButton(qta.icon('fa5s.trash', color='white'), " Remove selected")
        btn_remove.clicked.connect(self.remove_domain)
        group_layout.addWidget(btn_remove)
        group.setLayout(group_layout)
        layout.addWidget(group)
        
        btn_save = QPushButton(qta.icon('fa5s.save', color='white'), " Save settings")
        btn_save.clicked.connect(self.save_settings)
        layout.addWidget(btn_save)
    
    def on_custom_sound_toggled(self, checked):
        self.sound_file_edit.setEnabled(checked)
    
    def browse_sound_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Sound File", "", "Audio Files (*.wav)")
        if path:
            self.sound_file_edit.setText(path)
    
    def add_domain(self):
        domain = self.new_domain.text().strip().lower()
        if not domain:
            return
        if " " in domain or domain.count(".") < 1:
            QMessageBox.warning(self, "Error", "Invalid domain")
            return
        if "blocked_domains" not in self.settings:
            self.settings["blocked_domains"] = []
        if domain in self.settings["blocked_domains"]:
            QMessageBox.warning(self, "Duplicate", "Domain already added")
            return
        self.settings["blocked_domains"].append(domain)
        self.domains_list.addItem(domain)
        self.new_domain.clear()
        save_settings(self.settings)
        if self.filter_check.isChecked():
            ok, msg = enable_site_filter(self.settings["blocked_domains"])
            if not ok:
                QMessageBox.warning(self, "Error", msg)
        QMessageBox.information(self, "Success", f"Domain {domain} added.")
    
    def remove_domain(self):
        current = self.domains_list.currentItem()
        if not current:
            return
        domain = current.text()
        reply = QMessageBox.question(self, "Remove", f"Are you sure you want to remove {domain}?", QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            self.settings["blocked_domains"].remove(domain)
            self.domains_list.takeItem(self.domains_list.row(current))
            save_settings(self.settings)
            if self.filter_check.isChecked():
                ok, msg = enable_site_filter(self.settings["blocked_domains"])
                if not ok:
                    QMessageBox.warning(self, "Error", msg)
            QMessageBox.information(self, "Success", f"Domain {domain} removed.")
    
    def toggle_site_filter(self, state):
        if state == Qt.Checked:
            blocked = self.settings.get("blocked_domains", [])
            ok, msg = enable_site_filter(blocked)
            if ok:
                self.settings["site_filter_enabled"] = True
                save_settings(self.settings)
            QMessageBox.information(self, "Site filter", msg)
        else:
            ok, msg = disable_site_filter()
            if ok:
                self.settings["site_filter_enabled"] = False
                save_settings(self.settings)
            QMessageBox.information(self, "Site filter", msg)
    
    def save_settings(self):
        self.settings["encryption_password"] = self.pwd_edit.text()
        self.settings["alert_sound_enabled"] = self.sound_check.isChecked()
        selected_sound = self.sound_type.currentIndex()
        if selected_sound == 0:
            self.settings["alert_sound_type"] = "beep1"
        elif selected_sound == 1:
            self.settings["alert_sound_type"] = "beep2"
        elif selected_sound == 2:
            self.settings["alert_sound_type"] = "beep3"
        else:
            self.settings["alert_sound_type"] = "silent"
        self.settings["custom_sound_enabled"] = self.custom_sound_check.isChecked()
        self.settings["custom_sound_path"] = self.sound_file_edit.text()
        self.settings["default_report_format"] = self.report_format.currentText().lower()
        self.settings["camera_source"] = self.camera_source.text().strip()
        try:
            self.settings["camera_source"] = int(self.settings["camera_source"])
        except:
            pass
        self.settings["auto_theme"] = self.auto_theme_check.isChecked()
        thresholds = self.settings.get("user_thresholds", {})
        thresholds["ear_threshold"] = self.ear_slider.value() / 100.0
        self.settings["user_thresholds"] = thresholds
        self.monitor.EAR_THRESHOLD = thresholds["ear_threshold"]
        self.monitor.alert_enabled = self.settings["alert_sound_enabled"]
        self.monitor.alert_type = self.settings["alert_sound_type"]
        save_settings(self.settings)
        QMessageBox.information(self, "Settings", "Settings saved. Camera changes require restart.")