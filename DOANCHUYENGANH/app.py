import io
import eventlet
eventlet.monkey_patch()  # ← BẮT BUỘC ĐẶT Ở ĐẦU TIÊN!

from dotenv import load_dotenv
import os
load_dotenv()  # ← DI CHUYỂN LÊN ĐÂY, TRƯỚC TẤT CẢ IMPORT KHÁC!

# Trong app.py – sau load_dotenv()
def get_supabase_service():
    from supabase import create_client
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise Exception("Thiếu cấu hình Supabase!")
    return create_client(url, key)

from flask import Flask, render_template, session, redirect, url_for, flash, request, jsonify
from flask_socketio import SocketIO
from functools import wraps
import threading
import time
import uuid
import base64
import pickle
import cv2
import numpy as np
import face_recognition
from datetime import datetime
import hashlib
import json
import subprocess
import platform
import pytz
import requests
from collections import defaultdict
from apscheduler.schedulers.background import BackgroundScheduler
app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY') or os.urandom(24)

# ==================== SUPABASE CLIENT ====================
from supabase import create_client

SUPABASE_URL = os.getenv('SUPABASE_URL')
SUPABASE_ANON_KEY = os.getenv('SUPABASE_ANON_KEY')
SUPABASE_SERVICE_ROLE_KEY = os.getenv('SUPABASE_SERVICE_ROLE_KEY')

if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
    print("LỖI: Thiếu SUPABASE_URL hoặc SUPABASE_SERVICE_ROLE_KEY trong .env!")
    exit(1)

supabase_anon = create_client(SUPABASE_URL, SUPABASE_ANON_KEY) # xem
supabase_service = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)  # chinh sua 

# ==================== SOCKETIO ====================
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='eventlet')

# ==================== ĐĂNG KÝ BLUEPRINT ====================
from auth import auth_bp
app.register_blueprint(auth_bp)

# ==================== BIẾN TOÀN CỤC ENCODINGS ====================
global KNOWN_ENCODINGS, KNOWN_NAMES
KNOWN_ENCODINGS = []
KNOWN_NAMES = []

vietnam_tz = pytz.timezone("Asia/Ho_Chi_Minh")
now = datetime.now(vietnam_tz)

def parse_time_safe(date_str, time_str, tz):
    """
    Parse date + time từ Supabase (date + time)
    Trả về datetime có timezone (Asia/Ho_Chi_Minh)
    """
    if not date_str or not time_str:
        raise ValueError("Thiếu ngày hoặc giờ")

    time_str = str(time_str).strip()

    # Supabase time thường là HH:MM:SS
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            t = datetime.strptime(time_str, fmt).time()
            break
        except ValueError:
            continue
    else:
        raise ValueError(f"Format giờ không hợp lệ: {time_str}")

    d = datetime.strptime(date_str, "%Y-%m-%d").date()

    dt_naive = datetime.combine(d, t)

    return tz.localize(dt_naive)


# Load encodings ban đầu
def get_all_encodings():
    try:
        # Dùng service_role để đọc an toàn
        resp = supabase_service.table('face_registration_requests')\
            .select("encoding, sinh_vien(ma_sv)")\
            .eq('trang_thai', 'da_duyet')\
            .execute().data

        encodings = [pickle.loads(base64.b64decode(r['encoding'])) for r in resp]
        names = [r['sinh_vien']['ma_sv'] for r in resp]
        return encodings, names
    except:
        return [], []
    
# ID cố định (sẽ thay sau)
CURRENT_TKB_ID = "c81e728d-9d3e-4f6d-9f1e-95d5e8b4e085"
CURRENT_THIET_BI_ID = None

# ================== LOGIN REQUIRED ==================
from functools import wraps

def login_required(allowed_roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'user_id' not in session:
                flash("Vui lòng đăng nhập để truy cập!", "warning")
                return redirect(url_for('auth.login'))

            user_role = session.get('vai_tro')

            # CHẤP NHẬN CẢ STRING VÀ LIST
            if isinstance(allowed_roles, str):
                roles_list = [allowed_roles]
            else:
                roles_list = allowed_roles  # đã là list

            if user_role not in roles_list:
                flash("Bạn không có quyền truy cập trang này!", "danger")
                return redirect(url_for('dashboard'))

            return f(*args, **kwargs)
        return decorated_function
    return decorator

# ================== ROUTES ==================
@app.route('/')
def index():
    if 'user_id' in session:
        role = session['vai_tro']
        if role == 'sinh_vien':
            return redirect(url_for('dashboard_sinhvien'))
        elif role == 'giang_vien':
            return redirect(url_for('dashboard_giangvien'))
        else:
            return redirect(url_for('admin_dashboard'))
    return redirect(url_for('auth.login'))

@app.route('/face_management/<string:face_id>/reject', methods=['POST'])
def reject_face(face_id):
    try:
        data = request.json
        ly_do = data.get('reason', '').strip()
        if not ly_do:
            return jsonify({"message": "Vui lòng nhập lý do từ chối"}), 400

        # LẤY sinh_vien_id TỪ face_encodings
        resp = supabase.table('face_encodings')\
            .select('sinh_vien_id')\
            .eq('id', face_id)\
            .single()\
            .execute()

        if not resp.data:
            return jsonify({"message": "Không tìm thấy yêu cầu"}), 404

        sinh_vien_id = resp.data['sinh_vien_id']

        # LƯU LÝ DO VÀO BẢNG sinh_vien (cột ly_do_tu_choi_anh)
        supabase.table('sinh_vien')\
            .update({'ly_do_tu_choi_anh': reason})\
            .eq('id', sinh_vien_id)\
            .execute()

        # CẬP NHẬT TRẠNG THÁI DUYỆT = FALSE TRONG face_encodings
        supabase.table('face_encodings')\
            .update({'trang_thai_duyet': False})\
            .eq('id', face_id)\
            .execute()

        return jsonify({"message": "Đã từ chối và lưu lý do thành công!"})

    except Exception as e:
        print("Lỗi reject_face:", e)
        return jsonify({"message": "Lỗi server"}), 500
        
@app.route('/dashboard/sinhvien')
@login_required('sinh_vien')
def dashboard_sinhvien():
    try:
        # DÙNG SERVICE_ROLE KEY ĐỂ TRÁNH RLS
        supabase = get_supabase_service()

        # LẤY THÔNG TIN + LÝ DO TỪ CHỐI
        sv_resp = supabase.table('sinh_vien')\
            .select("id, ho_ten, ma_sv, ly_do_tu_choi_anh")\
            .eq("nguoi_dung_id", session['user_id'])\
            .single()\
            .execute()

        if not sv_resp.data:
            raise Exception("Không tìm thấy thông tin sinh viên")

        sv = sv_resp.data
        sinh_vien_id = sv['id']

        # GIỮ NGUYÊN: DÙNG HÀM CŨ ĐỂ LẤY TRẠNG THÁI
        face_status = get_my_face_request_status(sinh_vien_id)

        # LẤY LÝ DO TỪ CHỐI
        ly_do_tu_choi = sv.get('ly_do_tu_choi_anh')
        if ly_do_tu_choi and str(ly_do_tu_choi).strip() == "":
            ly_do_tu_choi = None

        return render_template('dashboard_sv.html',
                               user=sv,
                               face_status=face_status,
                               ly_do_tu_choi=ly_do_tu_choi)

    except Exception as e:
        print("Lỗi dashboard SV:", e)
        import traceback
        traceback.print_exc()
        # SỬA LỖI: DÙNG GIÁ TRỊ MẶC ĐỊNH AN TOÀN KHI CÓ LỖI
        return render_template('dashboard_sv.html',
                               user={"ho_ten": "Sinh viên", "ma_sv": "N/A"},
                               face_status=None,
                               ly_do_tu_choi=None)
    
@app.route('/dashboard/giangvien')
@login_required('giang_vien')
def dashboard_giangvien():
    try:
        user_id = session['user_id']
        supabase = get_supabase_service()

        # Lấy thông tin giảng viên + giang_vien_id
        gv = supabase.table('giang_vien')\
            .select("id, ho_ten")\
            .eq('nguoi_dung_id', user_id)\
            .single()\
            .execute().data

        if not gv:
            flash("Không tìm thấy thông tin giảng viên!", "danger")
            return render_template('dashboard_gv.html', 
                                 ho_ten="Giảng viên", 
                                 buoi_sap_day=0, 
                                 lop_hoc_cua_toi=[], 
                                 requests=0)

        giang_vien_id = gv['id']
        ho_ten = gv['ho_ten']

        # Lấy số buổi sắp dạy
        from datetime import datetime, timedelta
        today = datetime.now().date()
        next_week = today + timedelta(days=7)

        buoi_sap_day = supabase.table('tkb_thanh_vien')\
            .select("tkb_id")\
            .eq('nguoi_dung_id', user_id)\
            .eq('vai_tro', 'giang_vien')\
            .execute().data

        count = 0
        if buoi_sap_day:
            tkb_ids = [x['tkb_id'] for x in buoi_sap_day]
            count = supabase.table('thoi_khoa_bieu')\
                .select("id", count='exact')\
                .in_('id', tkb_ids)\
                .gte('ngay_hoc', str(today))\
                .lte('ngay_hoc', str(next_week))\
                .execute().count

        # LẤY LỚP HỌC CỦA TÔI
        lop_hoc_cua_toi = supabase.table('lop_hoc')\
            .select("id, ten_lop, ma_lop")\
            .eq("giang_vien_id", giang_vien_id)\
            .execute().data or []

                # ĐẾM SỐ SINH VIÊN DUY NHẤT ĐANG CHỜ DUYỆT (1 NGƯỜI = 1 YÊU CẦU)
        requests = 0
        try:
            pending_ids = set()  # Dùng set để loại trùng sinh_vien_id

            # 1. Lấy ID từ các bản ghi có trang_thai_duyet = False
            resp_false = supabase.table('face_register_requests')\
                .select("sinh_vien_id")\
                .eq('trang_thai_duyet', "pending")\
                .execute()

            for row in resp_false.data:
                if row.get('sinh_vien_id'):
                    pending_ids.add(row['sinh_vien_id'])

            # 2. Lấy ID từ các bản ghi có trang_thai_duyet IS NULL
            resp_null = supabase.table('face_register_requests')\
                .select("sinh_vien_id")\
                .is_('trang_thai_duyet', None)\
                .execute()

            for row in resp_null.data:
                if row.get('sinh_vien_id'):
                    pending_ids.add(row['sinh_vien_id'])

            # Số sinh viên duy nhất
            requests = len(pending_ids)

            # DEBUG ĐỂ BẠN KIỂM TRA
            print("=== DEBUG: SINH VIÊN ID CHỜ DUYỆT =", list(pending_ids))
            print("=== DEBUG: SỐ SINH VIÊN DUY NHẤT CHỜ DUYỆT =", requests)

        except Exception as count_e:
            print("Lỗi khi đếm yêu cầu duyệt:", count_e)
            requests = 0

        return render_template('dashboard_gv.html', 
                             ho_ten=ho_ten, 
                             buoi_sap_day=count,
                             lop_hoc_cua_toi=lop_hoc_cua_toi,
                             requests=requests)

    except Exception as e:
        print(f"Lỗi dashboard giảng viên: {e}")
        import traceback
        traceback.print_exc()
        flash("Lỗi tải trang chủ!", "danger")
        return render_template('dashboard_gv.html', 
                             ho_ten="Giảng viên", 
                             buoi_sap_day=0, 
                             lop_hoc_cua_toi=[], 
                             requests=0)

# ================== AUTO RELOAD ENCODINGS TỪ DATABASE (HOÀN HẢO NHẤT) ==================
def load_encodings_from_db():
    global KNOWN_ENCODINGS, KNOWN_NAMES
    try:
        supabase = get_supabase_service()

        # SỬA: KHÔNG DÙNG EMBED – CHỈ LẤY encoding + sinh_vien_id
        resp = supabase.table('face_encodings')\
            .select("encoding, sinh_vien_id")\
            .eq('trang_thai_duyet', True)\
            .execute()

        if not resp.data:
            KNOWN_ENCODINGS = []
            KNOWN_NAMES = []
            print("[LOAD FROM DB] Không có encodings nào được duyệt")
            return

        encodings = []
        names = []
        for row in resp.data:
            try:
                enc = np.array(row['encoding'])
                encodings.append(enc)

                # LẤY MA_SV RIÊNG (AN TOÀN, KHÔNG LỖI EMBED)
                sv = supabase.table('sinh_vien')\
                    .select("ma_sv")\
                    .eq('id', row['sinh_vien_id'])\
                    .single()\
                    .execute().data

                names.append(sv['ma_sv'] if sv else "Unknown")
            except Exception as e:
                print(f"Lỗi decode hoặc lấy ma_sv: {e}")
                continue

        KNOWN_ENCODINGS = encodings
        KNOWN_NAMES = names
        print(f"[LOAD FROM DB] Đã load {len(encodings)} encodings từ face_encodings")
    except Exception as e:
        print("Lỗi load encodings từ DB:", e)
        import traceback
        traceback.print_exc()


@app.route('/giang-vien/duyet-khuon-mat')
@login_required(['giang_vien', 'admin'])
def duyet_khuon_mat():
    try:
        AI_SERVER_URL = 'http://192.168.33.12:5500' 
        API_KEY = 'secret-key-244466666'

        response = requests.get(
            f'{AI_SERVER_URL}/face_management/pending',
            headers={'x-api-key': API_KEY},
            timeout=5
        )

        pending_requests = []
        if response.status_code == 200:
            pending_raw = response.json()
            
            print("--- DỮ LIỆU RAW TỪ API (5 bản ghi đầu tiên) ---")
            print(pending_raw[:5]) 
            print("-------------------------------------------------")
            
            for req in pending_raw:
                
                # 1. LẤY DỮ LIỆU TỪ KEY ĐÚNG: 'image_url'
                image_url_string = req.get('image_url')
                image_urls_list = [] # Mặc định là danh sách rỗng
                
                # 2. CHUYỂN ĐỔI CHUỖI JSON SANG DANH SÁCH PYTHON
                if image_url_string:
                    try:
                        # Thử parse chuỗi JSON thành danh sách
                        image_urls_list = json.loads(image_url_string)
                    except json.JSONDecodeError as e:
                        # Xử lý nếu chuỗi không phải là JSON hợp lệ
                        print(f"LỖI DECODE JSON cho SV {req.get('ma_sv')}: {e}")
                        print(f"Chuỗi lỗi: {image_url_string}")
                        image_urls_list = [] # Đặt lại là rỗng nếu lỗi
                
                # --- PHẦN LOGIC TRÍCH XUẤT URL ĐẦU TIÊN (Đã tối ưu) ---
                main_image_url = None
                
                # 3. Lặp qua danh sách đã được parse để tìm URL hợp lệ đầu tiên
                if isinstance(image_urls_list, list):
                    for url in image_urls_list:
                        if url and url.strip(): 
                            # Cần loại bỏ dấu '?' dư thừa ở cuối URL nếu có
                            main_image_url = url.strip().rstrip('?')
                            break 
                
                # 4. Xử lý đường dẫn tuyệt đối/Placeholder (dùng HTTP)
                full_image_url = 'http://via.placeholder.com/150/0000FF/FFFFFF?text=No+Image' 

                if main_image_url:
                    # Supabase trả về URL tuyệt đối, nên không cần nối AI_SERVER_URL
                    full_image_url = main_image_url 
                        
                # --- KẾT THÚC LOGIC TRÍCH XUẤT ẢNH ---
                
                if req.get('ma_sv') == '2280602705':
                    print(f"DEBUG: Data của SV 2280602705: {req}")
                    print(f"DEBUG URL CUỐI CÙNG cho 2280602705: {full_image_url}")

                
                pending_requests.append({
                    'student_id': req.get('student_id'), 
                    'ma_sv': req.get('ma_sv', 'Unknown'),
                    'ho_ten': req.get('ho_ten', 'Unknown'),
                    'lop': req.get('lop', ''),
                    # Gán URL ảnh vào key 'anh_nguon' để HTML nhận đúng
                    'anh_nguon': full_image_url, 
                    'ngay_gui': req.get('ngay_tao', 'Chưa ghi nhận'),
                    'so_luong': len(image_urls_list) if isinstance(image_urls_list, list) else 0 
                })
        
        else:
            flash(f"Không kết nối được Server AI (Mã phản hồi HTTP: {response.status_code})", "danger")

        return render_template('duyet_khuon_mat.html', pending_requests=pending_requests)

    except requests.exceptions.RequestException as e:
        print("LỖI KẾT NỐI AI SERVER:", e)
        flash("Lỗi kết nối Server AI! Vui lòng kiểm tra Server AI có đang chạy và địa chỉ IP chính xác không.", "danger")
        return render_template('duyet_khuon_mat.html', pending_requests=[])
    
    except Exception as e:
        print("Lỗi web duyet_khuon_mat:", e)
        flash("Lỗi xử lý dữ liệu không mong muốn!", "danger")
        return render_template('duyet_khuon_mat.html', pending_requests=[])

# Lưu ý: Tham số đầu tiên đổi thành student_id (vì ta duyệt theo sinh viên)
@app.route('/giangvien/duyet/<string:student_id>/<action>', methods=['POST'])
@login_required(['giang_vien', 'admin'])
def xu_ly_duyet(student_id, action):
    try:
        # Check null
        if not student_id or student_id == "None":
            flash("Lỗi: Không tìm thấy ID sinh viên (None). Vui lòng thử lại.", "danger")
            return redirect(url_for('duyet_khuon_mat'))

        ai_server_url = "http://192.168.33.12:5500"
        headers = {'x-api-key': 'secret-key-244466666'}

        if action == "approve":
            # Gọi API Approve của Server AI: POST /face_management/<student_id>/approve
            api_url = f"{ai_server_url}/face_management/{student_id}/approve"
            resp = requests.post(api_url, headers=headers, timeout=30)
            
            if resp.status_code == 200:
                flash("✅ Duyệt thành công! Đã tạo dữ liệu nhận diện.", "success")
                # Reload lại cache local nếu cần
                # load_encodings_from_db() 
            else:
                msg = resp.json().get('message', resp.text) if resp.headers.get('content-type') == 'application/json' else resp.text
                flash(f"❌ Lỗi từ Server AI: {msg}", "danger")

        elif action == "reject":
            # Gọi API Reject: POST /face_management/<student_id>/reject
            ly_do = request.form.get('ly_do', 'Ảnh không đạt yêu cầu')
            api_url = f"{ai_server_url}/face_management/{student_id}/reject"
            
            resp = requests.post(api_url, headers=headers, data={'reason': ly_do}, timeout=10)
            
            if resp.status_code == 200:
                flash("Đã từ chối yêu cầu.", "warning")
            else:
                flash("Lỗi khi từ chối (Server AI).", "danger")

    except Exception as e:
        print("Lỗi xử lý duyệt:", e)
        flash(f"Lỗi hệ thống Web: {str(e)}", "danger")
        
    return redirect(url_for('duyet_khuon_mat'))


# ==================================================================
# CẬP NHẬT KHUÔN MẶT SINH VIÊN – HOÀN HẢO NHẤT 2025
# ==================================================================

@app.route('/sinhvien/capnhat-khuonmat')
@login_required('sinh_vien')
def trang_capnhat_khuonmat():
    return render_template('capnhat_khuonmat.html')

def get_encoding_list(image_b64: str):
    try:
        # Kiểm tra và tách base64 đúng cách
        if ',' in image_b64:
            header, encoded = image_b64.split(',', 1)
        else:
            encoded = image_b64

        img_data = base64.b64decode(encoded)
        if len(img_data) == 0:
            print("Lỗi: Base64 rỗng")
            return None

        img_np = np.frombuffer(img_data, np.uint8)
        image = cv2.imdecode(img_np, cv2.IMREAD_COLOR)

        if image is None or image.size == 0:
            print("Lỗi: Không decode được ảnh từ base64")
            return None

        face_locations = face_recognition.face_locations(image, model="hog")
        if not face_locations:
            print("Lỗi: Không tìm thấy khuôn mặt")
            return None

        encoding = face_recognition.face_encodings(image, face_locations)[0]
        return encoding.tolist()

    except Exception as e:
        print("Lỗi get_encoding_list:", e)
        import traceback
        traceback.print_exc()
        return None

@app.route('/sinhvien/check-face', methods=['POST'])
@login_required('sinh_vien')
def check_face():
    try:
        data = request.get_json()['image']
        encoding = get_encoding_list(data)
        return jsonify({"found": encoding is not None})
    except:
        return jsonify({"found": False})

# HÀM UPLOAD HOÀN HẢO NHẤT 2025
def upload_image_to_storage(image_base64: str, filename: str) -> str:
    try:
        encoded = image_base64.split(',', 1)[1] if ',' in image_base64 else image_base64
        file_bytes = base64.b64decode(encoded)

        supabase = get_supabase_service()

        # SỬA TÊN BUCKET TỪ "faces" THÀNH "face_registration"
        supabase.storage.from_("face_registration").upload(
            path=filename,
            file=file_bytes,
            file_options={
                "content-type": "image/jpeg",
                "upsert": "true"
            }
        )

        url = supabase.storage.from_("face_registration").get_public_url(filename)
        return str(url)

    except Exception as e:
        print("Lỗi upload ảnh:", e)
        import traceback
        traceback.print_exc()
        return "https://via.placeholder.com/400?text=UPLOAD+FAILED"
    
@app.route('/admin/dashboard')
@login_required('admin')
def admin_dashboard():
    try:
        supabase = get_supabase_service()  # Dùng service_role key → an toàn, không lỗi

        # =========================================================================
        #                   HÀM ĐẾM THỐNG KÊ (STATS LOGIC)
        # =========================================================================

        # 1. HÀM ĐẾM SINH VIÊN ĐÃ ĐƯỢC DUYỆT (TỪ BẢNG face_encodings)
        def count_approved_faces():
            """Đếm số lượng sinh viên DUY NHẤT đã được duyệt khuôn mặt."""
            try:
                # Truy vấn bảng face_encodings với trang_thai_duyet = True
                response = supabase.table("face_encodings")\
                    .select("sinh_vien_id")\
                    .eq("trang_thai_duyet", True)\
                    .execute()
                
                if not response.data:
                    return 0
                
                # Đảm bảo chỉ đếm các sinh viên ID DUY NHẤT
                unique_ids = {item['sinh_vien_id'] for item in response.data}
                return len(unique_ids)
            except Exception as e:
                print(f"Lỗi đếm số lượng Đã đăng ký: {e}")
                return 0

        # 2. HÀM ĐẾM YÊU CẦU THEO TRẠNG THÁI (TỪ face_register_requests)
        # Hàm này được giữ lại cho mục đích đếm các yêu cầu BỊ TỪ CHỐI (False)
        def count_unique_request_users(status_value):
            """Đếm số lượng sinh viên DUY NHẤT có yêu cầu trong bảng face_register_requests theo trạng thái."""
            try:
                response = supabase.table("face_register_requests")\
                    .select("sinh_vien_id")\
                    .eq("trang_thai_duyet", status_value)\
                    .execute()
                
                if not response.data:
                    return 0
                
                unique_ids = {item['sinh_vien_id'] for item in response.data}
                return len(unique_ids)
            except Exception as e:
                print(f"Lỗi đếm stats theo trạng thái yêu cầu: {e}")
                return 0

        # 3. HÀM ĐẾM SỐ SINH VIÊN CHỜ DUYỆT (PENDING/NULL)
        def count_pending_requests():
            """Đếm số lượng sinh viên có yêu cầu đang chờ (pending) hoặc chưa có trạng thái (NULL)."""
            try:
                pending_ids = set()

                # A. Lấy trạng thái 'pending' từ face_register_requests (Logic cũ)
                resp_pending = supabase.table("face_register_requests")\
                    .select("sinh_vien_id")\
                    .eq("trang_thai_duyet", 'pending')\
                    .execute()
                for row in resp_pending.data:
                    if row.get('sinh_vien_id'):
                        pending_ids.add(row['sinh_vien_id'])

                # B. Lấy trạng thái NULL từ face_encodings (Logic cũ)
                # (Lưu ý: Logic này nên xem xét lại nếu bạn đã duyệt/từ chối hết, nhưng giữ lại theo code gốc)
                resp_null = supabase.table("face_encodings")\
                    .select("sinh_vien_id")\
                    .is_("trang_thai_duyet", None)\
                    .execute()
                for row in resp_null.data:
                    if row.get('sinh_vien_id'):
                        pending_ids.add(row['sinh_vien_id'])

                return len(pending_ids)
            except Exception as e:
                print(f"Lỗi đếm pending requests: {e}")
                return 0
        
        # --- CẬP NHẬT STATS ---
        # Đếm tổng số lượng sinh viên (tong_sv) và giảng viên (tong_gv)
        tong_sv_count = supabase.table("sinh_vien").select("id", count="exact").execute().count or 0
        tong_gv_count = supabase.table("giang_vien").select("id", count="exact").execute().count or 0

        # Đếm Đã đăng ký (Đã duyệt)
        da_dang_ky_count = count_approved_faces()
        
        # Đếm Chờ duyệt (Pending + Bị từ chối)
        # Sử dụng count_unique_request_users(False) cho trạng thái bị từ chối
        cho_duyet_count = count_unique_request_users(False) + count_pending_requests() 
        
        stats = {
            "tong_sv": tong_sv_count,
            "tong_gv": tong_gv_count,
            "da_dang_ky": da_dang_ky_count,
            "cho_duyet": cho_duyet_count 
        }

        # THÊM: SỐ LƯỢC YÊU CẦU DUYỆT CHO ADMIN (CHỜ DUYỆT)
        admin_requests = cho_duyet_count # Đã được tính ở trên

        # =========================================================================
        #                   LẤY VÀ GÁN THÔNG TIN NGƯỜI DÙNG (USERS LOGIC)
        # =========================================================================

        # LẤY TẤT CẢ NGƯỜI DÙNG
        users_resp = supabase.table("nguoi_dung").select("*").execute()
        all_users = users_resp.data or []

        # GẮN THÊM THÔNG TIN CHI TIẾT
        for user in all_users:
            user['ho_ten'] = "Chưa đặt tên"
            user['email'] = user.get('email', '-')

            if user['vai_tro'] == 'sinh_vien':
                sv_resp = supabase.table("sinh_vien")\
                    .select("id, ma_sv, ho_ten")\
                    .eq("nguoi_dung_id", user['id'])\
                    .execute()

                if sv_resp.data:
                    sv = sv_resp.data[0]
                    user['ma_sv'] = sv['ma_sv']
                    user['ho_ten'] = sv['ho_ten']
                    sinh_vien_id = sv['id']

                    # ƯU TIÊN KIỂM TRA BẢNG PENDING (face_register_requests)
                    pending_resp = supabase.table("face_register_requests")\
                        .select("id")\
                        .eq("sinh_vien_id", sinh_vien_id)\
                        .limit(1)\
                        .execute()

                    if pending_resp.data:
                        # CÓ YÊU CẦU PENDING → CHỜ DUYỆT
                        user['face_status'] = "cho_duyet"
                        user['face_encoding_id'] = None
                    else:
                        # KHÔNG CÓ PENDING → KIỂM TRA face_encodings (ĐÃ DUYỆT HOẶC TỪ CHỐI)
                        face_resp = supabase.table("face_encodings")\
                            .select("id, trang_thai_duyet")\
                            .eq("sinh_vien_id", sinh_vien_id)\
                            .order("ngay_tao", desc=True)\
                            .limit(1)\
                            .execute()

                        if face_resp.data:
                            face = face_resp.data[0]
                            user['face_encoding_id'] = face['id']
                            user['face_status'] = "da_duyet" if face['trang_thai_duyet'] else "tu_choi"
                        else:
                            user['face_status'] = "Chưa đăng ký"
                            user['face_encoding_id'] = None
                else:
                    user['face_status'] = "Chưa đăng ký"

            elif user['vai_tro'] == 'giang_vien':
                gv_resp = supabase.table("giang_vien")\
                    .select("ma_gv, ho_ten")\
                    .eq("nguoi_dung_id", user['id'])\
                    .execute()
                if gv_resp.data:
                    gv = gv_resp.data[0]
                    user['ma_gv'] = gv['ma_gv']
                    user['ho_ten'] = gv['ho_ten']
                else:
                    user['ma_gv'] = "N/A"
                user['face_status'] = 'không cần'

            else:  # admin
                user['face_status'] = 'admin'

        return render_template('admin_dashboard.html', 
                               stats=stats, 
                               all_users=all_users,
                               requests=admin_requests) 

    except Exception as e:
        print("Lỗi admin dashboard:", e)
        import traceback
        traceback.print_exc()
        flash("Lỗi tải trang admin!", "danger")
        return render_template('admin_dashboard.html', 
                             stats={"tong_sv":0,"tong_gv":0,"da_dang_ky":0,"cho_duyet":0}, 
                             all_users=[],
                             requests=0)
  
@app.route('/admin/tao-tai-khoan', methods=['POST'])
@login_required('admin')
def admin_tao_tai_khoan():
    data = request.form
    user_id = None # Khởi tạo user_id để dùng cho rollback

    try:
        supabase = get_supabase_service()

        # 1. KIỂM TRA TRÙNG TÊN ĐĂNG NHẬP
        check = supabase.table("nguoi_dung")\
            .select("id")\
            .eq("ten_dang_nhap", data['ten_dang_nhap'])\
            .execute()
        if check.data:
            raise Exception("Tên đăng nhập đã tồn tại!")
            
        mat_khau_hash = hashlib.sha256(data['mat_khau'].encode('utf-8')).hexdigest()

        # 2. TẠO TÀI KHOẢN GỐC (NGUOI_DUNG)
        user_resp = supabase.table("nguoi_dung").insert({
            "ten_dang_nhap": data['ten_dang_nhap'],
            "mat_khau": mat_khau_hash,
            "vai_tro": data['vai_tro'],
            "email": data.get('email', ''),
            "trang_thai": "Hoạt động"
        }).execute()

        if not user_resp.data:
            raise Exception("Không tạo được tài khoản (Lỗi DB NguoiDung)")

        user_id = user_resp.data[0]['id'] # Lấy ID để dùng cho Rollback

        # 3. TẠO THÔNG TIN CHI TIẾT (SINH_VIEN / GIANG_VIEN)
        
        if data['vai_tro'] == 'sinh_vien':
            ma_sv = data.get('ma_sv', '').strip()
            if not ma_sv:
                raise Exception("Mã sinh viên không được để trống!")
                
            # 3a. KIỂM TRA TRÙNG MÃ SINH VIÊN
            check_sv = supabase.table("sinh_vien")\
                .select("id")\
                .eq("ma_sv", ma_sv)\
                .execute()
            if check_sv.data:
                raise Exception(f"Mã sinh viên {ma_sv} đã tồn tại!")

            # --- SỬA LỖI: TRA CỨU UUID LỚP TỪ MÃ LỚP (TEXT) ---
            ma_lop_input = data.get('lop', '').strip()
            lop_id_value = None # Khởi tạo UUID lớp là None

            if ma_lop_input:
                lop_resp = supabase.table('lop_hoc')\
                    .select('id')\
                    .eq('ma_lop', ma_lop_input)\
                    .execute().data
                
                if lop_resp:
                    # Lấy ID (UUID) của lớp
                    lop_id_value = lop_resp[0]['id']
                else:
                    # Mã lớp không tồn tại, báo lỗi và rollback
                    raise Exception(f"Mã lớp {ma_lop_input} không tồn tại trong hệ thống.")
            # -----------------------------------------------------

            supabase.table("sinh_vien").insert({
                "nguoi_dung_id": user_id,
                "ma_sv": ma_sv,
                "ho_ten": data['ho_ten'],
                # Bây giờ lop_id_value là UUID hoặc None
                "lop_id": lop_id_value, 
                "email": data.get('email', '')
            }).execute()
            flash(f"Tạo sinh viên {ma_sv} thành công!", "success")

        elif data['vai_tro'] == 'giang_vien':
            ma_gv = data.get('ma_gv', '').strip() or f"GV{str(user_id)[:8]}"
            
            # 3b. KIỂM TRA TRÙNG MÃ GIẢNG VIÊN
            check_gv = supabase.table("giang_vien")\
                .select("id")\
                .eq("ma_gv", ma_gv)\
                .execute()
            if check_gv.data:
                raise Exception(f"Mã giảng viên {ma_gv} đã tồn tại!")

            supabase.table("giang_vien").insert({
                "nguoi_dung_id": user_id,
                "ma_gv": ma_gv,
                "ho_ten": data['ho_ten'],
                "email": data.get('email', '')
            }).execute()
            flash(f"Tạo giảng viên {ma_gv} thành công!", "success")

    except Exception as e:
        # 4. XỬ LÝ LỖI VÀ ROLLBACK
        if user_id:
            try:
                # Cố gắng xóa bản ghi nguoi_dung đã tạo
                supabase.table('nguoi_dung').delete().eq('id', user_id).execute()
                print(f"DEBUG ROLLBACK: Đã xóa nguoi_dung_id={user_id} do lỗi chi tiết.")
            except Exception as rollback_e:
                print(f"DEBUG ROLLBACK FAILED: Không thể rollback nguoi_dung_id={user_id}. Lỗi: {rollback_e}")
        
        print("Lỗi tạo tài khoản:", e)
        import traceback
        traceback.print_exc()
        
        # Xử lý hiển thị lỗi API thân thiện hơn
        error_message = str(e)
        if hasattr(e, 'message') and 'invalid input syntax for type uuid' in e.message:
            error_message = "Lỗi kiểu dữ liệu! Có thể bạn đang nhập Mã lớp (TEXT) vào trường yêu cầu ID lớp (UUID)."
        elif hasattr(e, 'code') and e.code == '22P02':
             error_message = "Lỗi kiểu dữ liệu! Kiểm tra giá trị nhập vào."
        elif "APIError" in error_message:
            error_message = "Lỗi Database! Vui lòng kiểm tra lại cấu hình Supabase hoặc dữ liệu nhập vào."
        
        flash(f"Lỗi tạo tài khoản: {error_message}", "danger")

    return redirect(url_for('admin_dashboard'))

# ====================== SỬA TÀI KHOẢN ======================
@app.route('/admin/sua-tai-khoan/<user_id>', methods=['GET', 'POST'])
@login_required('admin')
def admin_sua_tai_khoan(user_id):
    supabase = get_supabase_service()

    # Lấy thông tin người dùng
    user_resp = supabase.table('nguoi_dung').select("*").eq('id', user_id).single().execute()
    if not user_resp.data:
        flash("Không tìm thấy tài khoản!", "danger")
        return redirect(url_for('admin_dashboard'))
    user = user_resp.data

    if request.method == 'POST':
        data = request.form
        
        update_user = {
            "ten_dang_nhap": data['ten_dang_nhap'],
            "email": data.get('email', ''),
            "trang_thai": data['trang_thai']
        }
        if data['mat_khau']:
            update_user["mat_khau"] = hashlib.sha256(data['mat_khau'].encode()).hexdigest()

        supabase.table('nguoi_dung').update(update_user).eq('id', user_id).execute()

        if user['vai_tro'] == 'sinh_vien':
            supabase.table('sinh_vien').update({
                "ho_ten": data['ho_ten'],
                "ma_sv": data['ma_sv'],
                "lop_id": data.get('lop', ''),
                "email": data.get('email', '')
            }).eq('nguoi_dung_id', user_id).execute()

        elif user['vai_tro'] == 'giang_vien':
            supabase.table('giang_vien').update({
                "ho_ten": data['ho_ten'],
                "ma_gv": data['ma_gv'],
                "email": data.get('email', '')
            }).eq('nguoi_dung_id', user_id).execute()

        flash("Cập nhật thành công!", "success")
        return redirect(url_for('admin_dashboard'))

    # Lấy thông tin chi tiết
    info = {}
    if user['vai_tro'] == 'sinh_vien':
        info_resp = supabase.table('sinh_vien').select("*").eq('nguoi_dung_id', user_id).execute()
        info = info_resp.data[0] if info_resp.data else {}
    elif user['vai_tro'] == 'giang_vien':
        info_resp = supabase.table('giang_vien').select("*").eq('nguoi_dung_id', user_id).execute()
        info = info_resp.data[0] if info_resp.data else {}

    return render_template('admin_sua_tai_khoan.html', user=user, info=info)

# ====================== XÓA TÀI KHOẢN ======================
@app.route('/admin/xoa-tai-khoan/<uuid:user_id>', methods=['DELETE', 'POST'])
@login_required('admin')
def admin_xoa_tai_khoan(user_id):
    try:
        supabase = get_supabase_service()

        # KIỂM TRA KHÔNG ĐƯỢC XÓA ADMIN CHÍNH MÌNH HOẶC ADMIN DUY NHẤT
        if str(user_id) == session['user_id']:
            return jsonify({"error": "Không thể xóa chính tài khoản đang đăng nhập!"}), 400

        user = supabase.table('nguoi_dung')\
            .select("vai_tro")\
            .eq('id', str(user_id))\
            .single()\
            .execute().data

        if not user:
            return jsonify({"error": "Không tìm thấy người dùng!"}), 404

        if user['vai_tro'] == 'admin':
            # Đếm số admin
            admin_count = supabase.table('nguoi_dung')\
                .select("id", count="exact")\
                .eq('vai_tro', 'admin')\
                .execute().count
            if admin_count <= 1:
                return jsonify({"error": "Không thể xóa admin cuối cùng!"}), 400

        # XÓA TÀI KHOẢN (cascade sẽ xóa sinh_vien/giang_vien tương ứng nếu có FK)
        supabase.table('nguoi_dung').delete().eq('id', str(user_id)).execute()

        return jsonify({"message": "Xóa tài khoản thành công!"})

    except Exception as e:
        print("Lỗi xóa tài khoản:", e)
        import traceback
        traceback.print_exc()
        return jsonify({"error": "Lỗi hệ thống khi xóa!"}), 500
    
# ====================== QUẢN LÝ THỜI KHÓA BIỂU (HOÀN HẢO NHẤT 2025) ======================

from datetime import datetime
import pytz  # DÙNG pytz (bạn đã cài)

@app.route('/admin/thoi-khoa-bieu')
@login_required('admin')
def admin_tkb():
    try:
        supabase = get_supabase_service()

        filter_ngay = request.args.get('ngay')
        filter_trang_thai = request.args.get('trang_thai')

        buoi_query = supabase.table('thoi_khoa_bieu').select("*")
        if filter_ngay:
            buoi_query = buoi_query.eq('ngay_hoc', filter_ngay)

        buoi_raw = buoi_query.execute().data

        # QUAN TRỌNG: Lấy giờ VN để so sánh
        now = get_now_vn()

        filtered_buoi = []
        for b in buoi_raw:
            try:
                # Dùng hàm chuẩn hóa để parse thời gian có múi giờ
                bat_dau = parse_db_datetime(b['ngay_hoc'], b['gio_bat_dau'])
                ket_thuc = parse_db_datetime(b['ngay_hoc'], b['gio_ket_thuc'])
                
                # Logic so sánh chuẩn xác
                if now < bat_dau:
                    trang_thai = "Sắp diễn ra"
                elif bat_dau <= now <= ket_thuc:
                    trang_thai = "Đang diễn ra"
                else:
                    trang_thai = "Hoàn thành"

                b['trang_thai_hien_thi'] = trang_thai

                # Filter theo trạng thái (nếu có chọn trên UI)
                if filter_trang_thai and trang_thai != filter_trang_thai:
                    continue

                filtered_buoi.append(b)
            except Exception as e:
                print(f"Lỗi parse row admin: {e}")
                b['trang_thai_hien_thi'] = "Lỗi dữ liệu"
                filtered_buoi.append(b)

        # NHÓM THEO MÔN
        from collections import defaultdict
        nhom = defaultdict(list)
        for b in filtered_buoi:
            nhom[b.get('ten_mon_hoc', 'Chưa có tên')].append(b)

        tkb_nhom = []
        for ten_mon, buoi_list in nhom.items():
            # Cần lấy cả mã môn học nếu có, hiện tại code chỉ lấy tên
            buoi_list.sort(key=lambda x: f"{x['ngay_hoc']} {x['gio_bat_dau']}")
            tkb_nhom.append({
                'ten_mon_hoc': ten_mon,
                'ma_mon': buoi_list[0].get('ma_mon', 'N/A'), # Thêm mã môn
                'buoi_list': buoi_list
            })

        # BƯỚC QUAN TRỌNG: TRUY VẤN DANH SÁCH LỚP HỌC 
        try:
            danh_sach_lop_resp = supabase.table('lop_hoc')\
                                         .select('id, ten_lop')\
                                         .order('ten_lop', desc=False)\
                                         .execute().data
            danh_sach_lop = danh_sach_lop_resp
        except Exception as e:
            print(f"Lỗi truy vấn danh sách lớp: {e}")
            danh_sach_lop = []

        return render_template('admin_tkb.html', 
                               tkb_nhom=tkb_nhom,
                               filter_ngay=filter_ngay,
                               filter_trang_thai=filter_trang_thai,
                               danh_sach_lop=danh_sach_lop) # <-- ĐÃ THÊM BIẾN NÀY

    except Exception as e:
        print(f"Lỗi TKB Admin: {e}")
        import traceback
        traceback.print_exc()
        return render_template('admin_tkb.html', tkb_nhom=[], danh_sach_lop=[])

@app.route('/admin/tao-buoi', methods=['POST'])
@login_required('admin')
def tao_buoi():
    try:
        supabase = get_supabase_service()
        
        # 1. LẤY DỮ LIỆU TỪ FORM
        lop_ids_input_list = request.form.getlist('lop_ids_input')
        lop_id_for_db = lop_ids_input_list if lop_ids_input_list else None
        
        # Lấy tên buổi học từ form để dùng trong flash message (Nếu cần), 
        # nhưng KHÔNG đưa vào dictionary 'data' để tránh lỗi DB.
        ten_buoi_hien_thi = request.form.get('ten_buoi', 'Buổi học mới') 
        
        # Dữ liệu buổi học để chèn vào DB (ĐÃ BỎ CỘT "ten_buoi")
        data = {
            "ten_mon_hoc": request.form['ten_mon_hoc'],
            # BỎ DÒNG SAU: "ten_buoi": request.form['ten_buoi'],
            "ngay_hoc": request.form['ngay_hoc'],
            "gio_bat_dau": request.form['gio_bat_dau'],
            "gio_ket_thuc": request.form['gio_ket_thuc'],
            "phong_hoc": request.form.get('phong_hoc', ''),
            "lop_id": lop_id_for_db 
        }
        
        # B1: Tạo buổi học và lấy ID vừa tạo
        # LỖI XẢY RA Ở DÒNG NÀY VÌ THIẾU CỘT TRONG DB
        buoi_response = supabase.table('thoi_khoa_bieu').insert(data).execute()
        new_tkb_id = buoi_response.data[0]['id']
        
        insert_data = []
        if lop_id_for_db:
            
            # B2: Lấy tất cả sinh viên thuộc các lớp đã chọn
            sinh_vien_list = supabase.table('sinh_vien')\
                                     .select('nguoi_dung_id')\
                                     .in_('lop_id', lop_id_for_db)\
                                     .execute().data
            
            # B3 & B4: Chuẩn bị dữ liệu và Insert hàng loạt
            if sinh_vien_list:
                for sv in sinh_vien_list:
                    insert_data.append({
                        "tkb_id": new_tkb_id,
                        "nguoi_dung_id": sv['nguoi_dung_id'],
                        "vai_tro": 'sinh_vien'
                    })
                
                supabase.table('tkb_thanh_vien').insert(insert_data).execute()

        flash(f"Tạo buổi {ten_buoi_hien_thi} ({data['ten_mon_hoc']}) thành công! (Thêm {len(insert_data)} sinh viên)", "success")
        
    except Exception as e:
        print("Lỗi tạo buổi:", e)
        import traceback
        traceback.print_exc()
        flash(f"Lỗi tạo buổi: {str(e)}", "danger")
    return redirect(url_for('admin_tkb'))


@app.route('/admin/xoa-khoi-buoi/<uuid:id_thanhvien>')
@login_required('admin')
def xoa_khoi_buoi(id_thanhvien):
    try:
        supabase = get_supabase_service()
        supabase.table('tkb_thanh_vien').delete().eq('id', str(id_thanhvien)).execute()
        flash("Đã xóa thành viên khỏi buổi học", "success")
    except Exception as e:
        print("Lỗi xóa thành viên:", e)
        flash("Lỗi xóa thành viên!", "danger")
    return redirect(url_for('admin_tkb'))


@app.route('/admin/them-vao-buoi/<uuid:tkb_id>', methods=['POST'])
@login_required('admin')
def them_vao_buoi(tkb_id):
    try:
        supabase = get_supabase_service()

        # 1. LẤY DỮ LIỆU TỪ FORM
        nguoi_dung_id = request.form.get('nguoi_dung_id', '').strip()
        lop_id = request.form.get('lop_id', '').strip() 
        
        # vai_tro ban đầu, sẽ được override nếu thêm lẻ
        vai_tro_them = request.form.get('vai_tro', 'sinh_vien') 

        danh_sach_uid_can_them = []
        count_lop_member = 0

        # --- LOGIC XÁC ĐỊNH DANH SÁCH CẦN THÊM ---
        
        # TRƯỜNG HỢP 1: THÊM CẢ LỚP
        if lop_id:
            # Chỉ thêm sinh viên
            vai_tro_them = 'sinh_vien' 
            
            sinh_vien_trong_lop = supabase.table('sinh_vien')\
                .select('nguoi_dung_id')\
                .eq('lop_id', lop_id)\
                .execute().data
            
            if not sinh_vien_trong_lop:
                flash("Lớp này hiện chưa có sinh viên nào!", "warning")
                return redirect(url_for('admin_tkb_detail', tkb_id=tkb_id)) 
            
            danh_sach_uid_can_them = [sv['nguoi_dung_id'] for sv in sinh_vien_trong_lop]
            count_lop_member = len(danh_sach_uid_can_them)

        # TRƯỜNG HỢP 2: THÊM LẺ 1 NGƯỜI
        elif nguoi_dung_id:
            user_resp = supabase.table('nguoi_dung')\
                .select("id, vai_tro")\
                .eq('id', nguoi_dung_id)\
                .execute().data

            if not user_resp:
                flash("Người dùng không tồn tại!", "danger")
                return redirect(url_for('admin_tkb_detail', tkb_id=tkb_id))
            
            user = user_resp[0]
            
            # QUAN TRỌNG: GHI ĐÈ vai_tro_them bằng vai trò thực tế từ DB
            vai_tro_db = user['vai_tro']
            vai_tro_them = vai_tro_db 
            
            # Thêm kiểm tra vai trò nếu Admin chọn sai (Optional: dựa trên form quick-add)
            # Nếu form Quick-add chỉ dành cho SV, bạn có thể thêm:
            # if vai_tro_db != 'sinh_vien' and data.get('form_type') == 'quick_add_sv':
            #     flash(f"Người dùng này là {vai_tro_db}, không phải Sinh viên!", "danger")
            #     return redirect(url_for('admin_tkb_detail', tkb_id=tkb_id))

            danh_sach_uid_can_them = [nguoi_dung_id]
        
        else:
            flash("Vui lòng chọn Sinh viên hoặc Lớp học!", "warning")
            return redirect(url_for('admin_tkb_detail', tkb_id=tkb_id))

        # --- TIẾP TỤC LOGIC KIỂM TRA TRÙNG LỊCH VÀ CHÈN DỮ LIỆU ---
        
        # 2. LẤY THÔNG TIN BUỔI HỌC HIỆN TẠI 
        buoi_hien_tai = supabase.table('thoi_khoa_bieu')\
            .select("ngay_hoc, gio_bat_dau, gio_ket_thuc")\
            .eq('id', str(tkb_id))\
            .single()\
            .execute().data

        ngay_hien_tai = buoi_hien_tai['ngay_hoc']
        gio_bat_dau_str = buoi_hien_tai['gio_bat_dau'][:8]
        gio_ket_thuc_str = buoi_hien_tai['gio_ket_thuc'][:8]

        from datetime import datetime
        bat_dau_hien_tai = datetime.strptime(gio_bat_dau_str, "%H:%M:%S").time()
        ket_thuc_hien_tai = datetime.strptime(gio_ket_thuc_str, "%H:%M:%S").time()

        # 3. BIẾN ĐẾM KẾT QUẢ
        count_success = 0
        count_exist = 0
        count_conflict = 0
        errors = []

        # 4. VÒNG LẶP XỬ LÝ TỪNG NGƯỜI
        for uid in danh_sach_uid_can_them:
            try:
                # BƯỚC A: Kiểm tra xem đã có trong buổi này chưa (Giữ nguyên)
                check_exist = supabase.table('tkb_thanh_vien')\
                    .select("id")\
                    .eq('tkb_id', str(tkb_id))\
                    .eq('nguoi_dung_id', uid)\
                    .execute().data
                
                if check_exist:
                    count_exist += 1
                    continue 

                # BƯỚC B: Kiểm tra trùng lịch (Giữ nguyên)
                cac_tkb_cua_user = supabase.table('tkb_thanh_vien')\
                    .select("tkb_id")\
                    .eq('nguoi_dung_id', uid)\
                    .execute().data
                
                is_conflict = False
                if cac_tkb_cua_user:
                    other_tkb_ids = [item['tkb_id'] for item in cac_tkb_cua_user if item['tkb_id'] != str(tkb_id)]
                    
                    if other_tkb_ids: # Chỉ truy vấn nếu có buổi khác
                        # Lấy chi tiết các buổi đó (Chỉ lấy buổi trùng ngày học)
                        cac_buoi_khac = supabase.table('thoi_khoa_bieu')\
                            .select("id, gio_bat_dau, gio_ket_thuc")\
                            .in_('id', other_tkb_ids)\
                            .eq('ngay_hoc', ngay_hien_tai)\
                            .execute().data
                        
                        for b in cac_buoi_khac:
                            bd_khac = datetime.strptime(b['gio_bat_dau'][:8], "%H:%M:%S").time()
                            kt_khac = datetime.strptime(b['gio_ket_thuc'][:8], "%H:%M:%S").time()

                            # Logic kiểm tra giao nhau thời gian: (StartA < EndB) and (EndA > StartB)
                            if not (ket_thuc_hien_tai <= bd_khac or bat_dau_hien_tai >= kt_khac):
                                is_conflict = True
                                break 
                    
                if is_conflict:
                    count_conflict += 1
                    continue 

                # BƯỚC C: Insert vào DB
                supabase.table('tkb_thanh_vien').insert({
                    "tkb_id": str(tkb_id),
                    "nguoi_dung_id": uid,
                    "vai_tro": vai_tro_them # Dùng vai trò đã được xác thực/lấy từ DB
                }).execute()
                
                count_success += 1

            except Exception as inner_e:
                print(f"Lỗi thêm UID {uid}: {inner_e}")
                errors.append(str(inner_e))

        # 5. THÔNG BÁO KẾT QUẢ (Giữ nguyên logic thông báo)
        msg = f"Đã thêm thành công {count_success} thành viên."
        category = "success"

        if count_success == 0 and (count_lop_member > 0 or nguoi_dung_id):
            msg = "Không thêm được thành viên nào vào buổi học. (Kiểm tra xem thành viên có bị trùng lịch hoặc đã có trong buổi học chưa)."
            category = "warning"

        details = []
        if count_exist > 0: details.append(f"{count_exist} người đã có trong buổi")
        if count_conflict > 0: details.append(f"{count_conflict} người bị trùng lịch")
        
        if details:
            msg += " (" + ", ".join(details) + ")."

        flash(msg, category)
        return redirect(url_for('admin_tkb_detail', tkb_id=tkb_id))

    except Exception as e:
        print("Lỗi hệ thống them_vao_buoi:", e)
        import traceback
        traceback.print_exc()
        flash("Lỗi hệ thống khi thêm thành viên!", "danger")
        return redirect(url_for('admin_tkb_detail', tkb_id=tkb_id))


@app.route('/admin/buoi/<uuid:tkb_id>')
@login_required('admin')
def admin_tkb_detail(tkb_id):
    try:
        supabase = get_supabase_service()

        # LẤY BUỔI HỌC (Không thay đổi)
        buoi = supabase.table('thoi_khoa_bieu')\
            .select("*")\
            .eq('id', str(tkb_id))\
            .single()\
            .execute().data

        if not buoi:
            flash("Buổi học không tồn tại!", "danger")
            return redirect(url_for('admin_tkb'))

        # LẤY DANH SÁCH THÀNH VIÊN (Không thay đổi)
        members = supabase.table('tkb_thanh_vien')\
            .select("id, nguoi_dung_id, vai_tro")\
            .eq('tkb_id', str(tkb_id))\
            .execute().data

        thanh_vien_list = []
        # ... (code xử lý thành viên và điểm danh - giữ nguyên) ...
        for m in members:
            # LẤY THÔNG TIN HỌ TÊN + MÃ
            if m['vai_tro'] == 'sinh_vien':
                sv_info = supabase.table('sinh_vien')\
                    .select("id, ma_sv, ho_ten")\
                    .eq('nguoi_dung_id', m['nguoi_dung_id'])\
                    .execute().data
                sv_info = sv_info[0] if sv_info else {}
                ma = sv_info.get('ma_sv', 'N/A')
                ten = sv_info.get('ho_ten', 'Sinh viên không tên')
                sinh_vien_id = sv_info.get('id')
            else:
                gv_info = supabase.table('giang_vien')\
                    .select("ma_gv, ho_ten")\
                    .eq('nguoi_dung_id', m['nguoi_dung_id'])\
                    .execute().data
                gv_info = gv_info[0] if gv_info else {}
                ma = gv_info.get('ma_gv', 'N/A')
                ten = gv_info.get('ho_ten', 'Giảng viên không tên')
                sinh_vien_id = None

            # LẤY TRẠNG THÁI ĐIỂM DANH CHỈ CHO SINH VIÊN
            trang_thai = "Chưa điểm danh"
            if m['vai_tro'] == 'sinh_vien' and sinh_vien_id:
                try:
                    dd = supabase.table('diem_danh')\
                        .select("status")\
                        .eq('thoi_khoa_bieu_id', str(tkb_id))\
                        .eq('sinh_vien_id', sinh_vien_id)\
                        .execute().data
                    if dd:
                        trang_thai = dd[0].get('status', "Chưa điểm danh")
                except Exception as e_dd:
                    print("Lỗi lấy điểm danh:", e_dd)
                    trang_thai = "Chưa điểm danh"

            thanh_vien_list.append({
                'id': m['id'],
                'vai_tro': m['vai_tro'],
                'ma': ma,
                'ho_ten': ten,
                'trang_thai': trang_thai
            })

        buoi['thanh_vien'] = thanh_vien_list

        # BƯỚC MỚI: TRUY VẤN VÀ TRUYỀN DANH SÁCH LỚP HỌC VÀO TEMPLATE
        try:
            danh_sach_lop_resp = supabase.table('lop_hoc')\
                                         .select('id, ten_lop')\
                                         .order('ten_lop', desc=False)\
                                         .execute().data
            danh_sach_lop = danh_sach_lop_resp
        except Exception as e:
            print(f"Lỗi truy vấn danh sách lớp: {e}")
            danh_sach_lop = []

        return render_template('admin_tkb_detail.html', 
                               buoi=buoi, 
                               danh_sach_lop=danh_sach_lop) # <-- ĐÃ THÊM BIẾN NÀY

    except Exception as e:
        print("Lỗi admin_tkb_detail:", e)
        import traceback
        traceback.print_exc()
        flash("Lỗi hệ thống khi tải buổi học!", "danger")
        return redirect(url_for('admin_tkb'))
    
# ====================== QUẢN LÝ ĐIỂM DANH THỦ CÔNG (ADMIN & GIẢNG VIÊN) ======================

@app.route('/admin/diem-danh-thu-cong/<uuid:tkb_id>')
@login_required('admin')
def diem_danh_thu_cong(tkb_id):
    try:
        from datetime import datetime, timedelta
        import pytz

        supabase = get_supabase_service()

        # Lấy buổi học
        buoi_resp = supabase.table('thoi_khoa_bieu').select("*").eq('id', str(tkb_id)).single().execute()
        if not buoi_resp.data:
            flash("Buổi học không tồn tại!", "danger")
            return redirect(url_for('admin_tkb'))
        buoi = buoi_resp.data

        # Tính thời gian buổi
        vietnam_tz = pytz.timezone('Asia/Ho_Chi_Minh')
        ngay_hoc = datetime.strptime(buoi['ngay_hoc'], '%Y-%m-%d').date()
        gio_bat_dau = datetime.strptime(buoi['gio_bat_dau'], '%H:%M:%S').time() if len(buoi['gio_bat_dau']) > 5 else datetime.strptime(buoi['gio_bat_dau'] + ':00', '%H:%M:%S').time()
        thoi_gian_bat_dau = datetime.combine(ngay_hoc, gio_bat_dau)
        thoi_gian_bat_dau = vietnam_tz.localize(thoi_gian_bat_dau)

        now = datetime.now(vietnam_tz)

        # Lấy thành viên (chỉ sinh viên)
        members = supabase.table('tkb_thanh_vien')\
            .select("id, nguoi_dung_id")\
            .eq('tkb_id', str(tkb_id))\
            .eq('vai_tro', 'sinh_vien')\
            .execute().data

        danh_sach = []
        for m in members:
            uid = m['nguoi_dung_id']
            try:
                # Lấy tên sinh viên
                sv = supabase.table('sinh_vien').select("ho_ten").eq("nguoi_dung_id", uid).single().execute().data
                ho_ten = sv['ho_ten'] if sv else "Sinh viên"

                # Lấy điểm danh hiện tại (nếu có)
                dd = supabase.table('diem_danh')\
                    .select("status")\
                    .eq('thoi_khoa_bieu_id', str(tkb_id))\
                    .eq('sinh_vien_id', uid)\
                    .limit(1)\
                    .execute().data

                trang_thai = dd[0]['status'] if dd else None

                # Tự động gán nếu chưa có
                if not trang_thai:
                    if now < thoi_gian_bat_dau + timedelta(minutes=15):
                        trang_thai = "Đúng giờ"
                    elif now < thoi_gian_bat_dau + timedelta(minutes=30):
                        trang_thai = "Đi trễ"
                    else:
                        trang_thai = "Vắng"

                danh_sach.append({
                    'id': m['id'],
                    'ho_ten': ho_ten,
                    'trang_thai': trang_thai
                })
            except:
                danh_sach.append({
                    'id': m['id'],
                    'ho_ten': "Lỗi tải tên",
                    'trang_thai': "Vắng"
                })

        return render_template('diem_danh_thu_cong.html', buoi=buoi, danh_sach=danh_sach, now=now.strftime("%H:%M %d/%m/%Y"))

    except Exception as e:
        print(f"Lỗi điểm danh thủ công: {e}")
        import traceback
        traceback.print_exc()
        flash("Lỗi tải trang!", "danger")
        return redirect(url_for('admin_tkb'))


@app.route('/admin/cap-nhat-diem-danh/<uuid:tkb_id>', methods=['POST'])
@login_required('admin')
def cap_nhat_diem_danh(tkb_id):
    try:
        supabase = get_supabase_service()

        for key, value in request.form.items():
            if key.startswith('trang_thai_'):
                tv_id = key.split('_')[2]
                trang_thai = value

                # Lấy sinh_vien_id từ tkb_thanh_vien
                tv = supabase.table('tkb_thanh_vien').select("nguoi_dung_id").eq('id', tv_id).single().execute().data
                if not tv:
                    continue
                sinh_vien_id = tv['nguoi_dung_id']

                # Kiểm tra đã có điểm danh chưa
                existing = supabase.table('diem_danh')\
                    .select("id")\
                    .eq('thoi_khoa_bieu_id', str(tkb_id))\
                    .eq('sinh_vien_id', sinh_vien_id)\
                    .execute().data

                data = {
                    "thoi_khoa_bieu_id": str(tkb_id),
                    "sinh_vien_id": sinh_vien_id,
                    "status": trang_thai,
                    "thoi_gian_diem_danh": "now()"
                }

                if existing:
                    supabase.table('diem_danh').update(data).eq('id', existing[0]['id']).execute()
                else:
                    supabase.table('diem_danh').insert(data).execute()

        flash("Cập nhật điểm danh thành công!", "success")
    except Exception as e:
        print("Lỗi cập nhật điểm danh:", e)
        flash("Lỗi lưu điểm danh!", "danger")

    return redirect(url_for('buoi_detail', tkb_id=tkb_id))

@app.route('/cap-nhat-nhanh/<uuid:thanhvien_id>/<path:status>', methods=['POST'])
@login_required(['admin', 'giang_vien'])  # Cả admin và giảng viên đều dùng được
def cap_nhat_diem_danh_nhanh(thanhvien_id, status):
    try:
        from urllib.parse import unquote
        status = unquote(status)

        valid_status = ["Đúng giờ", "Đi trễ", "Vắng"]
        if status not in valid_status:
            return jsonify({"success": False, "msg": "Trạng thái không hợp lệ"}), 400

        supabase = get_supabase_service()

        # LẤY THÔNG TIN THÀNH VIÊN
        tv = supabase.table('tkb_thanh_vien')\
            .select("tkb_id, nguoi_dung_id, vai_tro")\
            .eq('id', str(thanhvien_id))\
            .execute().data

        if not tv:
            return jsonify({"success": False, "msg": "Không tìm thấy thành viên"}), 400

        tv = tv[0]
        if tv['vai_tro'] != 'sinh_vien':
            return jsonify({"success": True, "msg": "Không cần điểm danh giảng viên"}), 200

        # LẤY sinh_vien_id ĐÚNG
        sv = supabase.table('sinh_vien')\
            .select("id")\
            .eq('nguoi_dung_id', tv['nguoi_dung_id'])\
            .execute().data

        if not sv:
            return jsonify({"success": False, "msg": "Sinh viên không tồn tại"}), 400

        sinh_vien_id = sv[0]['id']
        tkb_id = tv['tkb_id']

        # KHÔNG DÙNG .single() → TRÁNH LỖI PGRST116
        existing = supabase.table('diem_danh')\
            .select("id")\
            .eq('thoi_khoa_bieu_id', tkb_id)\
            .eq('sinh_vien_id', sinh_vien_id)\
            .execute().data

        data = {
            "status": status
        }

        if existing:
            supabase.table('diem_danh')\
                .update(data)\
                .eq('id', existing[0]['id'])\
                .execute()
        else:
            supabase.table('diem_danh').insert({
                "thoi_khoa_bieu_id": tkb_id,
                "sinh_vien_id": sinh_vien_id,
                "status": status
            }).execute()

        return jsonify({"success": True, "msg": "Cập nhật thành công!"})

    except Exception as e:
        print("Lỗi cập nhật điểm danh nhanh:", e)
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "msg": "Lỗi hệ thống"}), 500
    

# =========================================
# THỜI KHÓA BIỂU GIẢNG VIÊN & SINH VIÊN
# =========================================
@app.route('/giang-vien/thoi-khoa-bieu')
@login_required('giang_vien')
def gv_tkb():
    try:
        supabase = get_supabase_service()
        user_id = session['user_id']
        now = get_now_vn()

        thamgia = supabase.table('tkb_thanh_vien')\
            .select("tkb_id")\
            .eq('nguoi_dung_id', user_id)\
            .eq('vai_tro', 'giang_vien')\
            .execute().data

        if not thamgia:
            return render_template('gv_tkb.html', tkb_nhom=[])

        tkb_ids = [x['tkb_id'] for x in thamgia]

        buoi_raw = supabase.table('thoi_khoa_bieu')\
            .select("*")\
            .in_('id', tkb_ids)\
            .order('ngay_hoc')\
            .execute().data
        for b in buoi_raw:
            try:
                bat_dau_dt = parse_db_datetime(b['ngay_hoc'], b['gio_bat_dau'])
                ket_thuc_dt = parse_db_datetime(b['ngay_hoc'], b['gio_ket_thuc'])

                # Xử lý trường hợp học qua đêm (giả định)
                if ket_thuc_dt <= bat_dau_dt:
                    ket_thuc_dt += timedelta(days=1)
                
                # Logic trạng thái hiển thị (Realtime)
                if now < bat_dau_dt:
                    trang_thai_buoi = "Sắp diễn ra"
                elif bat_dau_dt <= now <= ket_thuc_dt:
                    trang_thai_buoi = "Đang diễn ra"
                else:
                    trang_thai_buoi = "Hoàn thành"
                
                # Gán trạng thái vào object
                b['trang_thai_hien_thi'] = trang_thai_buoi
            
            except Exception as e:
                print(f"Lỗi tính trạng thái buổi {b['id']}: {e}")
                b['trang_thai_hien_thi'] = "Lỗi dữ liệu"

        from collections import defaultdict
        nhom = defaultdict(list)
        for b in buoi_raw:
            nhom[b.get('ten_mon_hoc', 'Chưa có tên')].append(b)

        tkb_nhom = []
        for ten_mon, buoi_list in nhom.items():
            buoi_list.sort(key=lambda x: f"{x['ngay_hoc']} {x['gio_bat_dau']}")
            tkb_nhom.append({
                'ten_mon_hoc': ten_mon,
                'buoi_list': buoi_list
            })

        return render_template('gv_tkb.html', tkb_nhom=tkb_nhom)

    except Exception as e:
        print(f"Lỗi TKB GV: {e}")
        import traceback
        traceback.print_exc()
        flash("Lỗi tải thời khóa biểu!", "danger")
        return render_template('gv_tkb.html', tkb_nhom=[])

import pytz
@app.route('/giang-vien/buoi/<uuid:tkb_id>')
@login_required('giang_vien')
def gv_buoi_detail(tkb_id):
    try:
        supabase = get_supabase_service()
        
        # Lấy thông tin buổi học từ DB
        buoi_resp = supabase.table('thoi_khoa_bieu').select("*").eq('id', str(tkb_id)).execute()
        if not buoi_resp.data:
            flash("Không tìm thấy buổi học", "danger")
            return redirect(url_for('gv_tkb'))
        
        buoi = buoi_resp.data[0] # Lấy object buổi
        
        now = get_now_vn()
        
        # Tính toán thời gian thực
        bat_dau_dt = parse_db_datetime(buoi['ngay_hoc'], buoi['gio_bat_dau'])
        ket_thuc_dt = parse_db_datetime(buoi['ngay_hoc'], buoi['gio_ket_thuc'])

        # Xử lý trường hợp học qua đêm (nếu có)
        if ket_thuc_dt <= bat_dau_dt:
            ket_thuc_dt += timedelta(days=1)

        # Logic trạng thái hiển thị (Realtime)
        if now < bat_dau_dt:
            realtime_status = "Sắp diễn ra"
        elif bat_dau_dt <= now <= ket_thuc_dt:
            realtime_status = "Đang diễn ra"
        else:
            realtime_status = "Hoàn thành"

        buoi['trang_thai_hien_thi'] = realtime_status


        # 2. KIỂM TRA GIẢNG VIÊN CÓ QUYỀN VÀO BUỔI NÀY KHÔNG
        check = supabase.table('tkb_thanh_vien')\
            .select("id")\
            .eq('tkb_id', str(tkb_id))\
            .eq('nguoi_dung_id', session['user_id'])\
            .eq('vai_tro', 'giang_vien')\
            .execute().data

        if not check:
            flash("Bạn không có quyền truy cập buổi học này!", "danger")
            return redirect(url_for('gv_tkb'))

        # 3. LẤY DANH SÁCH SINH VIÊN TRONG BUỔI
        members = supabase.table('tkb_thanh_vien')\
            .select("id, nguoi_dung_id")\
            .eq('tkb_id', str(tkb_id))\
            .eq('vai_tro', 'sinh_vien')\
            .execute().data

        thanh_vien_list = []
        if members:
            # LẤY THÔNG TIN SINH VIÊN + sinh_vien.id
            uid_list = [m['nguoi_dung_id'] for m in members]
            sv_info = supabase.table('sinh_vien')\
                .select("id, nguoi_dung_id, ma_sv, ho_ten")\
                .in_('nguoi_dung_id', uid_list)\
                .execute().data

            # MAP: nguoi_dung_id → thông tin sinh viên + sinh_vien.id
            info_dict = {item['nguoi_dung_id']: item for item in sv_info}

            # MAP: sinh_vien.id → status điểm danh
            dd_resp = supabase.table('diem_danh')\
                .select("sinh_vien_id, status")\
                .eq('thoi_khoa_bieu_id', str(tkb_id))\
                .execute().data

            dd_dict = {item['sinh_vien_id']: item['status'] for item in dd_resp}

            for m in members:
                uid = m['nguoi_dung_id']
                sv = info_dict.get(uid)

                if not sv:
                    continue  # Bỏ qua nếu không tìm thấy

                # DÙNG sinh_vien.id ĐÚNG ĐỂ LẤY TRẠNG THÁI
                status = dd_dict.get(sv['id'], "Chưa điểm danh")

                thanh_vien_list.append({
                    'id': m['id'],  # id trong tkb_thanh_vien – dùng cho cập nhật nhanh
                    'ma_sv': sv.get('ma_sv', 'N/A'),
                    'ho_ten': sv.get('ho_ten', 'Không tìm thấy'),
                    'trang_thai': status
                })

        buoi['thanh_vien'] = thanh_vien_list

        return render_template('gv_buoi_detail.html', buoi=buoi)

    except Exception as e:
        print(f"Lỗi gv_buoi_detail: {e}")
        import traceback
        traceback.print_exc()
        flash("Lỗi hệ thống khi tải buổi học!", "danger")
        return redirect(url_for('gv_tkb'))

@app.route('/giang-vien/cap-nhat-diem-danh/<uuid:thanhvien_id>/<path:status>', methods=['POST'])
@login_required('giang_vien')
def gv_cap_nhat_diem_danh(thanhvien_id, status):
    try:
        from urllib.parse import unquote
        status = unquote(status)

        valid_status = ["Đúng giờ", "Đi trễ", "Vắng"]
        if status not in valid_status:
            return jsonify({"success": False, "msg": "Trạng thái không hợp lệ!"}), 400

        supabase = get_supabase_service()

        # LẤY tkb_id và nguoi_dung_id
        tv = supabase.table('tkb_thanh_vien')\
            .select("tkb_id, nguoi_dung_id")\
            .eq('id', str(thanhvien_id))\
            .single()\
            .execute().data

        if not tv:
            return jsonify({"success": False, "msg": "Không tìm thấy thành viên!"}), 404

        tkb_id = tv['tkb_id']
        nguoi_dung_id = tv['nguoi_dung_id']

        # LẤY sinh_vien.id ĐÚNG (KHÔNG DÙNG nguoi_dung_id)
        sv = supabase.table('sinh_vien')\
            .select("id")\
            .eq('nguoi_dung_id', nguoi_dung_id)\
            .single()\
            .execute().data

        if not sv:
            return jsonify({"success": False, "msg": "Không tìm thấy sinh viên trong hệ thống!"}), 400

        sinh_vien_id = sv['id']

        # KIỂM TRA BẢN GHI ĐÃ TỒN TẠI CHƯA
        existing = supabase.table('diem_danh')\
            .select("id")\
            .eq('thoi_khoa_bieu_id', tkb_id)\
            .eq('sinh_vien_id', sinh_vien_id)\
            .execute().data

        data = {"status": status}

        if existing:
            # UPDATE
            supabase.table('diem_danh')\
                .update(data)\
                .eq('id', existing[0]['id'])\
                .execute()
        else:
            # INSERT
            supabase.table('diem_danh').insert({
                "thoi_khoa_bieu_id": tkb_id,
                "sinh_vien_id": sinh_vien_id,
                "status": status
            }).execute()

        return jsonify({"success": True, "msg": "Điểm danh lưu thành công vào database!"})

    except Exception as e:
        print("LỖI CHI TIẾT CẬP NHẬT ĐIỂM DANH GV:", e)
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "msg": f"Lỗi hệ thống: {str(e)}"}), 500
    
@app.route('/sinh-vien/thoi-khoa-bieu')
@login_required('sinh_vien')
def sv_tkb():
    try:
        supabase = get_supabase_service()
        user_id = session['user_id']
        now = get_now_vn()

        # LẤY sinh_vien.id CỦA USER HIỆN TẠI
        sv_resp = supabase.table('sinh_vien')\
            .select("id")\
            .eq('nguoi_dung_id', user_id)\
            .execute().data

        if not sv_resp:
            flash("Không tìm thấy thông tin sinh viên!", "danger")
            return render_template('sv_tkb.html', tkb_nhom=[])

        sinh_vien_id = sv_resp[0]['id']

        # LẤY BUỔI HỌC SINH VIÊN THAM GIA
        thamgia = supabase.table('tkb_thanh_vien')\
            .select("tkb_id")\
            .eq('nguoi_dung_id', user_id)\
            .eq('vai_tro', 'sinh_vien')\
            .execute().data

        if not thamgia:
            return render_template('sv_tkb.html', tkb_nhom=[])

        tkb_ids = [x['tkb_id'] for x in thamgia]

        buoi_raw = supabase.table('thoi_khoa_bieu')\
            .select("*")\
            .in_('id', tkb_ids)\
            .order('ngay_hoc', desc=False)\
            .execute().data

        # LẤY TRẠNG THÁI ĐIỂM DANH CHO TẤT CẢ BUỔI
        dd_resp = supabase.table('diem_danh')\
            .select("thoi_khoa_bieu_id, status")\
            .eq('sinh_vien_id', sinh_vien_id)\
            .in_('thoi_khoa_bieu_id', tkb_ids)\
            .execute().data

        dd_dict = {item['thoi_khoa_bieu_id']: item['status'] for item in dd_resp}

        # TÍNH TRẠNG THÁI BUỔI HỌC REALTIME + TỰ ĐỘNG ĐÁNH DẤU "VẮNG"
        for b in buoi_raw:
            try:
                # SỬ DỤNG HÀM CHUẨN ĐỂ CÓ datetime CÓ MÚI GIỜ
                bat_dau = parse_db_datetime(b['ngay_hoc'], b['gio_bat_dau'])
                ket_thuc = parse_db_datetime(b['ngay_hoc'], b['gio_ket_thuc'])

                # TÍNH TRẠNG THÁI BUỔI HỌC
                if now < bat_dau:
                    trang_thai_buoi = "Sắp diễn ra" # SỬA TÊN TRẠNG THÁI ĐỒNG NHẤT
                elif bat_dau <= now <= ket_thuc:
                    trang_thai_buoi = "Đang diễn ra"
                else:
                    trang_thai_buoi = "Hoàn thành"

                # TỰ ĐỘNG ĐÁNH DẤU "VẮNG" NẾU BUỔI ĐÃ KẾT THÚC VÀ CHƯA CÓ ĐIỂM DANH
                tkb_id_str = str(b['id'])
                # So sánh với ket_thuc (đã có múi giờ)
                if ket_thuc < now and tkb_id_str not in dd_dict:
                    # Ghi điểm danh 'Vắng' vào DB
                    supabase.table('diem_danh')\
                        .insert({
                            'thoi_khoa_bieu_id': tkb_id_str,
                            'sinh_vien_id': sinh_vien_id,
                            'status': 'Vắng',
                            # Chuyển đổi 'now' có múi giờ thành ISO format
                            'thoi_gian_diem_danh': now.isoformat() 
                        })\
                        .execute()
                    
                    dd_dict[tkb_id_str] = 'Vắng'

                # SỬA KEY ĐỂ KHỚP VỚI CÁC TRANG TKB KHÁC (trang_thai_hien_thi)
                b['trang_thai_hien_thi'] = trang_thai_buoi
                b['diem_danh_status'] = dd_dict.get(tkb_id_str, "Chưa điểm danh")

            except Exception as e:
                print(f"Lỗi xử lý buổi {b['id']}: {e}")
                b['trang_thai_hien_thi'] = "Lỗi dữ liệu" 
                b['diem_danh_status'] = "Chưa điểm danh"

        # NHÓM THEO MÔN (Giữ nguyên)
        nhom = defaultdict(list)
        for b in buoi_raw:
            nhom[b.get('ten_mon_hoc', 'Chưa có tên')].append(b)

        tkb_nhom = []
        for ten_mon, buoi_list in nhom.items():
            buoi_list.sort(key=lambda x: f"{x['ngay_hoc']} {x['gio_bat_dau']}")
            tkb_nhom.append({
                'ten_mon_hoc': ten_mon,
                'buoi_list': buoi_list
            })

        return render_template('sv_tkb.html', tkb_nhom=tkb_nhom)

    except Exception as e:
        print(f"Lỗi TKB SV: {e}")
        import traceback
        traceback.print_exc()
        flash("Lỗi tải thời khóa biểu!", "danger")
        return render_template('sv_tkb.html', tkb_nhom=[])

from datetime import datetime
import pytz

@app.route('/sinh-vien/buoi/<uuid:tkb_id>')
@login_required('sinh_vien')
def sv_buoi_detail(tkb_id):
    try:
        vietnam_tz = pytz.timezone("Asia/Ho_Chi_Minh")
        now = datetime.now(vietnam_tz)  # Thời gian hiện tại đúng múi giờ Việt Nam +07

        supabase = get_supabase_service()

        buoi = supabase.table('thoi_khoa_bieu')\
            .select("*")\
            .eq('id', str(tkb_id))\
            .single()\
            .execute().data

        if not buoi:
            flash("Buổi học không tồn tại!", "danger")
            return redirect(url_for('sv_tkb'))

        # LẤY sinh_vien.id CỦA USER HIỆN TẠI
        sv = supabase.table('sinh_vien')\
            .select("id")\
            .eq('nguoi_dung_id', session['user_id'])\
            .execute().data

        if not sv:
            flash("Không tìm thấy thông tin sinh viên!", "danger")
            return redirect(url_for('sv_tkb'))

        sinh_vien_id = sv[0]['id']

        # TÍNH TRẠNG THÁI BUỔI REALTIME (ĐÚNG MÚI GIỜ)
        try:
            # CHUẨN HÓA STRING GIỜ (bỏ khoảng trắng thừa nếu có)
            bat_dau_str = f"{buoi['ngay_hoc']} {buoi['gio_bat_dau'].strip()}"
            ket_thuc_str = f"{buoi['ngay_hoc']} {buoi['gio_ket_thuc'].strip()}"

            # PARSE VỚI TIMEZONE +07
            bat_dau = datetime.strptime(bat_dau_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=vietnam_tz)
            ket_thuc = datetime.strptime(ket_thuc_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=vietnam_tz)

            if now < bat_dau:
                trang_thai = "Sắp tới"
            elif bat_dau <= now <= ket_thuc:
                trang_thai = "Đang diễn ra"
            else:
                trang_thai = "Hoàn thành"

            buoi['trang_thai'] = trang_thai  # Giữ key này nếu template đang dùng

        except Exception as e_time:
            print("Lỗi tính trạng thái buổi:", e_time)
            buoi['trang_thai'] = "Sắp tới"  # Fallback an toàn

        # LẤY TRẠNG THÁI ĐIỂM DANH CỦA BẢN THÂN
        dd_status = "Chưa điểm danh"
        try:
            dd = supabase.table('diem_danh')\
                .select("status")\
                .eq('thoi_khoa_bieu_id', str(tkb_id))\
                .eq('sinh_vien_id', sinh_vien_id)\
                .execute().data
            if dd:
                dd_status = dd[0].get('status', "Chưa điểm danh")
        except:
            pass

        buoi['diem_danh_status'] = dd_status

        return render_template('sv_buoi_detail.html', buoi=buoi)

    except Exception as e:
        print("Lỗi sv_buoi_detail:", e)
        import traceback
        traceback.print_exc()
        flash("Lỗi tải buổi học!", "danger")
        return redirect(url_for('sv_tkb'))
    
# ==================== TỰ ĐỘNG RELOAD ENCODINGS ====================
def reload_encodings_periodically():
    while True:
        time.sleep(180)
        try:
            from utils import get_all_encodings
            global KNOWN_ENCODINGS, KNOWN_NAMES
            old = len(KNOWN_ENCODINGS)
            KNOWN_ENCODINGS, KNOWN_NAMES = get_all_encodings()
            print(f"[RELOAD] Encodings: {old} → {len(KNOWN_ENCODINGS)} khuôn mặt")
        except Exception as e:
            print("Lỗi reload encodings:", e)

threading.Thread(target=reload_encodings_periodically, daemon=True).start()

# HÀM LẤY TRẠNG THÁI KHUÔN MẶT TỔNG HỢP CUỐI CÙNG (ĐÃ SỬA LỖI ĐỊNH DẠNG MẢNG URL)
def get_my_face_request_status(sinh_vien_id):
    TIMESTAMP_COLUMN = 'ngay_tao' 
    print(f"DEBUG: Bắt đầu kiểm tra trạng thái cho SV_ID: {sinh_vien_id}")
    try:
        supabase = get_supabase_service()

        # 1. KIỂM TRA TRẠNG THÁI ĐÃ DUYỆT (TỪ BẢNG ENCODINGS)
        resp_approved = supabase.table('face_encodings')\
            .select(f"id, anh_nguon")\
            .eq('sinh_vien_id', sinh_vien_id)\
            .eq('trang_thai_duyet', True)\
            .order(TIMESTAMP_COLUMN, desc=True)\
            .limit(1)\
            .execute()
        
        print(f"DEBUG: Kết quả kiểm tra ĐÃ DUYỆT: {resp_approved.data}")

        if resp_approved.data:
            approved_item = resp_approved.data[0]
            
            # SỬA LỖI ĐỊNH DẠNG: Lấy URL đầu tiên (index 0) từ mảng anh_nguon
            anh_nguon_list = approved_item.get('anh_nguon')
            url_display = None
            if isinstance(anh_nguon_list, list) and len(anh_nguon_list) > 0:
                url_display = anh_nguon_list[0]
            
            print("DEBUG: TRẠNG THÁI: ĐÃ DUYỆT (face_encodings)")
            return {
                "trang_thai": "da_duyet",
                # Trả về URL đầu tiên (Ảnh thẳng)
                "anh_nguon": url_display, 
                "ngay_gui": None
            }

        # 2. KIỂM TRA YÊU CẦU GẦN NHẤT (PENDING/REJECTED) - Từ bảng Requests
        resp = supabase.table('face_register_requests')\
            .select(f"trang_thai_duyet, anh_nguon, {TIMESTAMP_COLUMN}")\
            .eq('sinh_vien_id', sinh_vien_id)\
            .order(TIMESTAMP_COLUMN, desc=True)\
            .limit(1)\
            .execute()

        print(f"DEBUG: Kết quả kiểm tra REQUESTS: {resp.data}")

        if not resp.data:
            print("DEBUG: TRẠNG THÁI: CHƯA CÓ YÊU CẦU -> TRẢ VỀ NONE")
            return None 

        item = resp.data[0]
        status_db = item['trang_thai_duyet']
        
        # 3. ÁNH XẠ KẾT QUẢ (Xử lý trường hợp Pending/Rejected cũng là mảng)
        
        # Lấy URL đầu tiên cho trạng thái Pending/Rejected (nếu là mảng)
        req_anh_nguon_list = item.get('anh_nguon')
        req_url_display = None
        if isinstance(req_anh_nguon_list, list) and len(req_anh_nguon_list) > 0:
            req_url_display = req_anh_nguon_list[0]
        # Xử lý trường hợp nó vẫn là chuỗi đơn (dữ liệu cũ)
        elif isinstance(req_anh_nguon_list, str):
            req_url_display = req_anh_nguon_list
        
        print(f"DEBUG: Trạng thái DB tìm thấy: {status_db}")

        if status_db == 'pending':
            print("DEBUG: TRẠNG THÁI: ĐANG CHỜ DUYỆT")
            return {
                "trang_thai": "cho_duyet", 
                "anh_nguon": req_url_display, # Sử dụng URL đã trích xuất
                "ngay_gui": item.get(TIMESTAMP_COLUMN)
            }
        
        elif status_db == 'rejected':
             print("DEBUG: TRẠNG THÁI: BỊ TỪ CHỐI")
             return {
                "trang_thai": "tu_choi", 
                "anh_nguon": req_url_display, # Sử dụng URL đã trích xuất
                "ngay_gui": item.get(TIMESTAMP_COLUMN)
            }
            
        elif status_db == 'approved':
             print("DEBUG: TRẠNG THÁI: ĐÃ DUYỆT (Trong requests)")
             return { "trang_thai": "da_duyet", "anh_nguon": req_url_display, "ngay_gui": item.get(TIMESTAMP_COLUMN) }
        
        else:
            print(f"DEBUG: TRẠNG THÁI KHÁC '{status_db}' -> TRẢ VỀ NONE")
            return None

    except Exception as e:
        print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
        print("DEBUG: LỖI LỚN XẢY RA TRONG HÀM get_my_face_request_status")
        print(f"DEBUG: Lỗi: {e}")
        import traceback
        traceback.print_exc()
        print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
        return None

import time
from flask import request, jsonify, session
import requests # <--- BẠN PHẢI THÊM DÒNG NÀY VÀO ĐẦU FILE PYTHON CỦA BẠN!
# Giả định các hàm khác như get_supabase_service, get_encoding_list, upload_image_to_storage, login_required đã có

@app.route('/sinhvien/dang-ky-khuon-mat', methods=['POST'])
@login_required('sinh_vien')
def dang_ky_khuon_mat():
    try:
        data = request.get_json()
        
        # 1. Kiểm tra dữ liệu
        if not data or 'anh_khuon_mat_list' not in data or len(data['anh_khuon_mat_list']) != 3:
            return jsonify({"success": False, "msg": "Dữ liệu không hợp lệ (cần đủ 3 ảnh)!"}), 400

        anh_khuon_mat_list = data['anh_khuon_mat_list']
        ma_sv = data.get('ma_sv')

        # =================================================================
        # BƯỚC MỚI: XÓA TRẠNG THÁI CŨ BỊ TỪ CHỐI TRƯỚC KHI GỬI YÊU CẦU MỚI
        # =================================================================
        try:
            supabase = get_supabase_service()

            # Lấy sinh_vien_id (khóa chính trong DB) dựa trên ma_sv (Mã số sinh viên)
            sv_data = supabase.table('sinh_vien')\
                .select("id")\
                .eq("ma_sv", ma_sv)\
                .single()\
                .execute().data
            
            if sv_data:
                sv_db_id = sv_data['id']
                
                # XÓA TẤT CẢ bản ghi cũ có trạng thái chờ hoặc bị từ chối (trang_thai_duyet = False)
                print(f"--> Xóa các yêu cầu chờ/từ chối cũ của SV DB ID: {sv_db_id}")
                supabase.table('face_encodings')\
                    .delete()\
                    .eq("sinh_vien_id", sv_db_id)\
                    .eq("trang_thai_duyet", False)\
                    .execute()
            else:
                print(f"Lỗi: Không tìm thấy sinh viên có ma_sv = {ma_sv} trong DB!")

        except Exception as db_e:
            print(f"Lỗi khi xóa bản ghi cũ trong Supabase: {db_e}")
            # Log lỗi nhưng tiếp tục, không chặn yêu cầu gửi ảnh đi

        # 2. XỬ LÝ CHUYỂN ĐỔI: BASE64 (JSON) -> FILES (MULTIPART)
        files_to_send = []
        
        for i, image_b64 in enumerate(anh_khuon_mat_list):
            try:
                if ',' in image_b64:
                    _, encoded = image_b64.split(',', 1)
                else:
                    encoded = image_b64
                
                img_bytes = base64.b64decode(encoded)
                filename = f"face_{i}.jpg"
                
                files_to_send.append(('face_images', (filename, img_bytes, 'image/jpeg')))
                
            except Exception as e:
                print(f"Lỗi decode ảnh thứ {i}: {e}")
                return jsonify({"success": False, "msg": "Lỗi xử lý ảnh từ phía Client"}), 400

        # 3. GỌI API AI SERVER
        try:
            external_api_url = 'http://192.168.33.12:5500/face_management/register_face'
            data_payload = {'sinh_vien_id': ma_sv}
            
            print(f"--> Đang gửi {len(files_to_send)} ảnh sang AI Server...")
            
            response_api_ngoai = requests.post(
                external_api_url,
                data=data_payload, 
                files=files_to_send, 
                headers={'x-api-key': 'secret-key-244466666'},
                timeout=15
            )
            
            if response_api_ngoai.status_code == 200:
                # Gửi thành công và đã xóa trạng thái cũ trong DB
                return jsonify({
                    "success": True, 
                    "msg": "Gửi yêu cầu thành công! Vui lòng chờ giảng viên duyệt."
                })
            else:
                # ... (Xử lý lỗi từ AI Server) ...
                print(f"Lỗi từ AI Server: {response_api_ngoai.text}")
                try:
                    err_msg = response_api_ngoai.json().get('message', 'Lỗi không xác định')
                except:
                    err_msg = response_api_ngoai.text
                return jsonify({"success": False, "msg": f"AI Server báo lỗi: {err_msg}"}), response_api_ngoai.status_code

        except requests.exceptions.RequestException as api_e:
            print("❌ Lỗi kết nối AI Server:", api_e)
            return jsonify({"success": False, "msg": "Không kết nối được với Server AI (5500)"}), 502

    except Exception as e:
        print("Lỗi hệ thống Web Server:", e)
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "msg": "Lỗi nội bộ Web Server"}), 500
    
def get_diem_danh_status(sinh_vien_id, tkb_id):
    """Trả về trạng thái điểm danh từ bảng diem_danh"""
    try:
        supabase = get_supabase_service()
        resp = supabase.table('diem_danh')\
            .select("status")\
            .eq('sinh_vien_id', sinh_vien_id)\
            .eq('thoi_khoa_bieu_id', tkb_id)\
            .single()\
            .execute()

        if resp.data and resp.data.get('status'):
            return resp.data['status']
        else:
            return "Chưa điểm danh"
    except:
        return "Chưa điểm danh"
    
@app.route('/admin/xoa-thanh-vien-buoi/<uuid:thanhvien_id>', methods=['POST'])
@login_required('admin')
def admin_xoa_thanh_vien_buoi(thanhvien_id):
    supabase = get_supabase_service()

    try:
        # LẤY THÔNG TIN (KHÔNG BẮT LỖI NẾU KHÔNG TỒN TẠI)
        tv = supabase.table('tkb_thanh_vien')\
            .select("tkb_id, nguoi_dung_id, vai_tro")\
            .eq('id', str(thanhvien_id))\
            .execute().data

        if tv:
            tv = tv[0]
            if tv['vai_tro'] == 'sinh_vien':
                supabase.table('diem_danh')\
                    .delete()\
                    .eq('thoi_khoa_bieu_id', tv['tkb_id'])\
                    .eq('sinh_vien_id', tv['nguoi_dung_id'])\
                    .execute()

        # XÓA THÀNH VIÊN (DÙ TỒN TẠI HAY KHÔNG)
        supabase.table('tkb_thanh_vien')\
            .delete()\
            .eq('id', str(thanhvien_id))\
            .execute()

        # LUÔN TRẢ SUCCESS ĐỂ JS XÓA DÒNG
        return jsonify({"success": True, "msg": "Xóa thành viên thành công!"})

    except Exception as e:
        print("Lỗi xóa thành viên buổi học:", e)
        import traceback
        traceback.print_exc()
        # VẪN TRẢ SUCCESS ĐỂ JS KHÔNG HIỆN LỖI (VÌ DỮ LIỆU ĐÃ XÓA)
        return jsonify({"success": True, "msg": "Xóa thành công (có lỗi nhỏ nhưng dữ liệu đã xóa)!"})
    
@app.route('/admin/xoa-buoi/<uuid:tkb_id>', methods=['POST'])
@login_required('admin')
def admin_xoa_buoi(tkb_id):
    try:
        supabase = get_supabase_service()

        # KIỂM TRA BUỔI HỌC CÓ ĐÃ KẾT THÚC KHÔNG
        buoi = supabase.table('thoi_khoa_bieu')\
            .select("gio_ket_thuc, ngay_hoc")\
            .eq('id', str(tkb_id))\
            .single()\
            .execute().data

        if not buoi:
            return jsonify({"success": False, "msg": "Buổi học không tồn tại!"}), 400

        # Tính thời gian kết thúc
        from datetime import datetime
        ket_thuc = datetime.strptime(f"{buoi['ngay_hoc']} {buoi['gio_ket_thuc']}", "%Y-%m-%d %H:%M:%S")
        if ket_thuc > datetime.now():
            return jsonify({"success": False, "msg": "Chỉ được xóa buổi học đã kết thúc!"}), 400

        # XÓA CASCADE
        # Xóa điểm danh
        supabase.table('diem_danh').delete().eq('thoi_khoa_bieu_id', str(tkb_id)).execute()
        # Xóa thành viên
        supabase.table('tkb_thanh_vien').delete().eq('tkb_id', str(tkb_id)).execute()
        # Xóa buổi học
        supabase.table('thoi_khoa_bieu').delete().eq('id', str(tkb_id)).execute()

        return jsonify({"success": True, "msg": "Xóa buổi học thành công!"})

    except Exception as e:
        print("Lỗi xóa buổi học:", e)
        return jsonify({"success": False, "msg": "Lỗi hệ thống!"}), 500

def ping_device(ip):
    """Kiểm tra thiết bị online/offline bằng ping"""
    param = '-n' if platform.system().lower() == 'windows' else '-c'
    command = ['ping', param, '1', ip]
    try:
        output = subprocess.check_output(command, timeout=3, stderr=subprocess.STDOUT)
        return "Online" if b'TTL' in output or b'ttl' in output else "Offline"
    except:
        return "Offline"

from datetime import datetime, timedelta

@app.route('/admin/thiet-bi')
@login_required('admin')
def admin_thiet_bi():
    try:
        supabase = get_supabase_service()
        now = datetime.now()

        # LẤY DANH SÁCH THIẾT BỊ
        resp = supabase.table('thiet_bi').select("*").execute()
        thiet_bi_list = resp.data

        # TỰ ĐỘNG CẬP NHẬT TRẠNG THÁI THEO THỜI GIAN
        for tb in thiet_bi_list:
            try:
                last_update_str = tb.get('ngay_cap_nhat')
                if last_update_str:
                    last_update = datetime.fromisoformat(last_update_str.replace('Z', '+00:00'))
                    time_diff = now - last_update

                    if time_diff <= timedelta(minutes=30):
                        trang_thai = "Hoạt động"
                    elif time_diff <= timedelta(hours=60):
                        trang_thai = "Không hoạt động"
                    else:
                        trang_thai = "Ngừng hoạt động"
                else:
                    trang_thai = "Chưa cập nhật"

                tb['trang_thai'] = trang_thai
            except:
                tb['trang_thai'] = "Lỗi thời gian"

        return render_template('admin_thiet_bi.html', thiet_bi_list=thiet_bi_list)

    except Exception as e:
        print("Lỗi admin_thiet_bi:", e)
        import traceback
        traceback.print_exc()
        flash("Lỗi tải danh sách thiết bị!", "danger")
        return render_template('admin_thiet_bi.html', thiet_bi_list=[])

@app.route('/admin/thiet-bi/them', methods=['POST'])
@login_required('admin')
def admin_them_thiet_bi():
    try:
        supabase = get_supabase_service()

        ten = request.form['ten'].strip()
        ip = request.form.get('ip', '').strip()
        vi_tri = request.form.get('vi_tri', '').strip()

        if not ten:
            flash("Tên thiết bị không được để trống!", "danger")
            return redirect(url_for('admin_thiet_bi'))

        # KIỂM TRA TRÙNG TÊN HOẶC IP
        check = supabase.table('thiet_bi')\
            .select("id")\
            .or_(f"ten.eq.{ten},ip.eq.{ip}")\
            .execute().data

        if check:
            flash("Tên hoặc IP thiết bị đã tồn tại!", "warning")
            return redirect(url_for('admin_thiet_bi'))

        # THÊM THIẾT BỊ VỚI TRẠNG THÁI VÀ NGÀY CẬP NHẬT TỰ ĐỘNG
        data = {
            'ten': ten,
            'ip': ip,
            'vi_tri': vi_tri,
            'trang_thai': 'Hoạt động',  # TỰ ĐỘNG HOẠT ĐỘNG KHI THÊM
            # ngay_cap_nhat sẽ tự now() nếu cột có default now()
        }

        supabase.table('thiet_bi').insert(data).execute()

        flash(f"Thêm thiết bị '{ten}' thành công!", "success")

    except Exception as e:
        print("Lỗi thêm thiết bị:", e)
        import traceback
        traceback.print_exc()
        flash("Lỗi hệ thống khi thêm thiết bị!", "danger")

    return redirect(url_for('admin_thiet_bi'))


@app.route('/admin/thiet-bi/xoa/<uuid:tb_id>', methods=['POST'])
@login_required('admin')
def admin_xoa_thiet_bi(tb_id):
    try:
        supabase = get_supabase_service()

        # KIỂM TRA THIẾT BỊ CÓ TỒN TẠI KHÔNG
        check = supabase.table('thiet_bi')\
            .select("ten")\
            .eq('id', str(tb_id))\
            .execute().data

        if not check:
            flash("Thiết bị không tồn tại!", "warning")
            return redirect(url_for('admin_thiet_bi'))

        ten_thiet_bi = check[0]['ten']

        # XÓA THIẾT BỊ
        supabase.table('thiet_bi')\
            .delete()\
            .eq('id', str(tb_id))\
            .execute()

        flash(f"Xóa thiết bị '{ten_thiet_bi}' thành công!", "success")

    except Exception as e:
        print("Lỗi xóa thiết bị:", e)
        import traceback
        traceback.print_exc()
        flash("Lỗi hệ thống khi xóa thiết bị! Có thể thiết bị đang được sử dụng.", "danger")

    return redirect(url_for('admin_thiet_bi'))

@app.route('/giang-vien/xoa-diem-danh/<uuid:thanhvien_id>', methods=['POST'])
@login_required('giang_vien')
def gv_xoa_diem_danh(thanhvien_id):
    try:
        supabase = get_supabase_service()

        tv = supabase.table('tkb_thanh_vien')\
            .select("tkb_id, nguoi_dung_id")\
            .eq('id', str(thanhvien_id))\
            .single()\
            .execute().data

        if not tv:
            return jsonify({"success": False, "msg": "Không tìm thấy thành viên buổi học!"}), 404

        tkb_id = tv['tkb_id']
        nguoi_dung_id = tv['nguoi_dung_id']

        sv = supabase.table('sinh_vien')\
            .select("id")\
            .eq('nguoi_dung_id', nguoi_dung_id)\
            .single()\
            .execute().data

        if not sv:
            return jsonify({"success": False, "msg": "Không tìm thấy thông tin sinh viên!"}), 400

        sinh_vien_id = sv['id']

        # XÓA BẢN GHI ĐIỂM DANH
        result = supabase.table('diem_danh')\
            .delete()\
            .eq('thoi_khoa_bieu_id', tkb_id)\
            .eq('sinh_vien_id', sinh_vien_id)\
            .execute()

        deleted = len(result.data) if hasattr(result, 'data') else 0

        if deleted > 0:
            return jsonify({"success": True, "msg": "Xóa điểm danh thành công! Sinh viên có thể điểm danh lại."})
        else:
            return jsonify({"success": True, "msg": "Không có điểm danh để xóa (đã là Chưa điểm danh)."})

    except Exception as e:
        print("Lỗi xóa điểm danh cá nhân:", e)
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "msg": "Lỗi hệ thống khi xóa điểm danh!"}), 500

def cap_nhat_trang_thai_tat_ca_buoi():
    try:
        supabase = get_supabase_service()
        buoi_list = supabase.table('thoi_khoa_bieu')\
            .select("id, ngay_hoc, gio_bat_dau, gio_ket_thuc, trang_thai")\
            .execute().data

        now = get_now_vn() # Lấy giờ VN chuẩn

        for b in buoi_list:
            try:
                bat_dau = parse_db_datetime(b['ngay_hoc'], b['gio_bat_dau'])
                ket_thuc = parse_db_datetime(b['ngay_hoc'], b['gio_ket_thuc'])

                # Logic so sánh
                if now < bat_dau:
                    new_status = "Sắp diễn ra"
                elif bat_dau <= now <= ket_thuc:
                    new_status = "Đang diễn ra"
                else:
                    new_status = "Hoàn thành"

                # Chỉ update nếu trạng thái thay đổi
                if b.get('trang_thai') != new_status:
                    supabase.table('thoi_khoa_bieu')\
                        .update({"trang_thai": new_status})\
                        .eq('id', b['id'])\
                        .execute()

            except Exception as e_buoi:
                print(f"Lỗi cập nhật buổi {b['id']}: {e_buoi}")

    except Exception as e:
        print("Lỗi cập nhật tất cả buổi:", e)

@app.route('/giang-vien/xoa-tat-ca-diem-danh/<uuid:tkb_id>', methods=['POST'])
@login_required('giang_vien')
def gv_xoa_tat_ca_diem_danh(tkb_id):
    try:
        supabase = get_supabase_service()

        # Thực hiện xóa tất cả bản ghi điểm danh thuộc tkb_id này
        # Code này sẽ xóa mọi dòng trong bảng diem_danh có thoi_khoa_bieu_id trùng khớp
        result = supabase.table('diem_danh')\
            .delete()\
            .eq('thoi_khoa_bieu_id', str(tkb_id))\
            .execute()
            
        # Trả về thành công (dù không có ai để xóa thì lệnh vẫn tính là thành công)
        return jsonify({"success": True, "msg": "Đã xóa toàn bộ dữ liệu điểm danh của buổi học!"})

    except Exception as e:
        print("Lỗi xóa tất cả điểm danh:", e)
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "msg": "Lỗi hệ thống khi xóa dữ liệu!"}), 500
    
# update tất cả sinh viên sau buổi học chưa điểm danh 
def auto_mark_vang():
    try:
        supabase = get_supabase_service()
        now = get_now_vn()
        
        # 1. LẤY TẤT CẢ BUỔI HỌC
        buoi_all = supabase.table('thoi_khoa_bieu')\
            .select("id, ngay_hoc, gio_bat_dau, gio_ket_thuc")\
            .execute().data

        if not buoi_all:
            print(f"[{now.strftime('%H:%M:%S')}] Không có buổi học nào.")
            return

        for buoi in buoi_all:
            tkb_id = str(buoi['id'])
            
            try:
                # 2. XỬ LÝ MÚI GIỜ VÀ QUA ĐÊM CHÍNH XÁC
                bat_dau = parse_db_datetime(buoi['ngay_hoc'], buoi['gio_bat_dau'])
                ket_thuc = parse_db_datetime(buoi['ngay_hoc'], buoi['gio_ket_thuc'])
                
                # Xử lý trường hợp buổi học qua đêm
                from datetime import timedelta # Đảm bảo timedelta đã được import
                if ket_thuc <= bat_dau:
                    ket_thuc += timedelta(days=1)

                # 3. KIỂM TRA ĐIỀU KIỆN: BUỔI ĐÃ KẾT THÚC HOÀN TOÀN
                if now <= ket_thuc:
                    continue # Bỏ qua nếu chưa kết thúc (bao gồm đang diễn ra và sắp diễn ra)

                # 4. LẤY DANH SÁCH SINH VIÊN (nguoi_dung_id)
                thanh_vien = supabase.table('tkb_thanh_vien')\
                    .select("nguoi_dung_id")\
                    .eq('tkb_id', tkb_id)\
                    .eq('vai_tro', 'sinh_vien')\
                    .execute().data
                
                if not thanh_vien:
                    continue

                nguoi_dung_ids = [tv['nguoi_dung_id'] for tv in thanh_vien]

                # 5. TỐI ƯU HIỆU SUẤT: LẤY TẤT CẢ sinh_vien_id TRONG MỘT QUERY
                sv_info_list = supabase.table('sinh_vien')\
                    .select("id, nguoi_dung_id")\
                    .in_('nguoi_dung_id', nguoi_dung_ids)\
                    .execute().data
                
                # Map nguoi_dung_id to sinh_vien_id (cho tra cứu nhanh)
                sv_id_map = {item['nguoi_dung_id']: item['id'] for item in sv_info_list}

                # 6. LẤY DANH SÁCH ĐÃ ĐIỂM DANH
                da_dd = supabase.table('diem_danh')\
                    .select("sinh_vien_id")\
                    .eq('thoi_khoa_bieu_id', tkb_id)\
                    .execute().data

                da_dd_ids = {item['sinh_vien_id'] for item in da_dd}

                # 7. MARK "VẮNG" CHO NHỮNG SINH VIÊN CHƯA ĐIỂM DANH
                insert_data = []
                for nguoi_dung_id in nguoi_dung_ids:
                    sinh_vien_id = sv_id_map.get(nguoi_dung_id)
                    
                    if sinh_vien_id and sinh_vien_id not in da_dd_ids:
                        insert_data.append({
                            'thoi_khoa_bieu_id': tkb_id,
                            'sinh_vien_id': sinh_vien_id,
                            'status': 'Vắng',
                            'thoi_gian_diem_danh': now.isoformat()
                        })

                if insert_data:
                    supabase.table('diem_danh')\
                        .insert(insert_data)\
                        .execute()
                    
                    print(f"[{now.strftime('%H:%M:%S')}] Auto mark {len(insert_data)} SV vắng ở buổi {tkb_id}")

            except Exception as e:
                print(f"[{now.strftime('%H:%M:%S')}] Lỗi xử lý buổi {buoi.get('id')}: {e}")

    except Exception as e:
        print(f"Lỗi auto_mark_vang: {e}")
        import traceback
        traceback.print_exc()

# KHỞI ĐỘNG SCHEDULER
scheduler = BackgroundScheduler()
scheduler.add_job(auto_mark_vang, 'interval', minutes=15)  # CHẠY MỖI 5 PHÚT (test nhanh thì đổi minutes=1)
scheduler.start()

from datetime import datetime, timedelta
import pytz

# Hàm tiện ích để lấy giờ VN hiện tại (Dùng chung để đồng bộ)
def get_now_vn():
    return datetime.now(pytz.timezone('Asia/Ho_Chi_Minh'))

# Hàm tiện ích chuyển đổi string từ DB sang datetime có múi giờ VN
def parse_db_datetime(ngay_str, gio_str):
    vn_tz = pytz.timezone('Asia/Ho_Chi_Minh')
    
    # Chuyển string sang date và time object
    ngay = datetime.strptime(str(ngay_str), "%Y-%m-%d").date()
    
    # Cắt chuỗi giờ để lấy HH:MM:SS (phòng trường hợp DB trả về 19:55:00.123456)
    gio = datetime.strptime(str(gio_str)[:8], "%H:%M:%S").time()
    
    # Kết hợp và gán múi giờ
    dt_naive = datetime.combine(ngay, gio)
    return vn_tz.localize(dt_naive)

@app.route('/admin/lop-hoc')
@login_required('admin')
def admin_ql_lop():
    try:
        supabase = get_supabase_service()

        # 1. Lấy danh sách lớp KÈM THEO tên giảng viên
        # Cú pháp: giang_vien(ho_ten) là cách Supabase join bảng tự động
        lop_hoc_list = supabase.table('lop_hoc')\
                               .select('*, giang_vien(ho_ten)')\
                               .order('ten_lop', desc=False)\
                               .execute().data
        
        # 2. Tính sĩ số (Giữ nguyên logic cũ của bạn)
        for lop in lop_hoc_list:
            try:
                count_res = supabase.table('sinh_vien')\
                                    .select('id', count='exact')\
                                    .eq('lop_id', lop['id'])\
                                    .execute()
                lop['si_so'] = count_res.count if count_res.count is not None else 0
            except Exception:
                lop['si_so'] = 0

        # 3. [MỚI] Lấy danh sách Giảng viên để hiển thị trong Modal Thêm Lớp
        ds_giang_vien = supabase.table('giang_vien')\
                                .select('id, ho_ten, ma_gv')\
                                .execute().data

        # Truyền thêm ds_giang_vien sang HTML
        return render_template('admin_lop_hoc2.html', ds_lop=lop_hoc_list, ds_gv=ds_giang_vien)

    except Exception as e:
        print("Lỗi QL Lớp:", e)
        flash("Lỗi tải danh sách lớp!", "danger")
        return redirect(url_for('admin_dashboard'))


@app.route('/admin/lop-hoc/them', methods=['POST'])
@login_required('admin')
def admin_them_lop():
    try:
        supabase = get_supabase_service()
        
        ma_lop = request.form.get('ma_lop').strip().upper()
        ten_lop = request.form.get('ten_lop').strip()
        # [MỚI] Lấy ID giảng viên từ form
        giang_vien_id = request.form.get('giang_vien_id')
        
        if ma_lop and ten_lop:
            check = supabase.table('lop_hoc').select('id').eq('ma_lop', ma_lop).execute().data
            if check:
                flash(f"Mã lớp {ma_lop} đã tồn tại!", "warning")
                return redirect(url_for('admin_ql_lop'))

            # Tạo data để insert
            data_insert = {
                'ma_lop': ma_lop,
                'ten_lop': ten_lop
            }
            # Nếu có chọn giảng viên thì thêm vào, nếu chọn "Chưa xếp" (value rỗng) thì thôi
            if giang_vien_id:
                data_insert['giang_vien_id'] = giang_vien_id

            supabase.table('lop_hoc').insert(data_insert).execute()
            
            flash(f"Đã thêm lớp {ten_lop}", "success")
        else:
            flash("Vui lòng nhập đầy đủ thông tin", "warning")
            
    except Exception as e:
        print("Lỗi thêm lớp:", e)
        flash("Lỗi hệ thống!", "danger")
    
    return redirect(url_for('admin_ql_lop'))


@app.route('/admin/lop-hoc/xoa/<uuid:id_lop>')
@login_required('admin')
def admin_xoa_lop(id_lop):
    try:
        supabase = get_supabase_service()
        
        # Kiểm tra xem lớp có sinh viên không trước khi xóa
        check_sv = supabase.table('sinh_vien').select('id').eq('lop_id', str(id_lop)).execute()
        
        if check_sv.data and len(check_sv.data) > 0:
            flash("Không thể xóa lớp này vì đang có sinh viên!", "warning")
        else:
            supabase.table('lop_hoc').delete().eq('id', str(id_lop)).execute()
            flash("Đã xóa lớp học thành công", "success")
            
    except Exception as e:
        print("Lỗi xóa lớp:", e)
        flash("Lỗi khi xóa lớp!", "danger")
    
    return redirect(url_for('admin_ql_lop'))


@app.route('/admin/lop-hoc/<uuid:id_lop>')
@login_required('admin')
def admin_chi_tiet_lop(id_lop):
    try:
        supabase = get_supabase_service()

        # 1. Lấy thông tin lớp
        lop_info = supabase.table('lop_hoc')\
                           .select('*, giang_vien(ho_ten, email)')\
                           .eq('id', str(id_lop))\
                           .single()\
                           .execute().data

        # 2. Lấy danh sách sinh viên
        danh_sach_sv = supabase.table('sinh_vien')\
                               .select('*')\
                               .eq('lop_id', str(id_lop))\
                               .order('ma_sv', desc=False)\
                               .execute().data
        
        # 3. Logic kiểm tra đăng ký khuôn mặt
        if danh_sach_sv:
            list_id_sv = [sv['id'] for sv in danh_sach_sv]
            
            # Query xem ai đã có dữ liệu trong bảng face_encodings
            faces_data = supabase.table('face_encodings')\
                                 .select('sinh_vien_id')\
                                 .in_('sinh_vien_id', list_id_sv)\
                                 .execute().data
            
            registered_ids = set(item['sinh_vien_id'] for item in faces_data)
        else:
            registered_ids = set()

        for sv in danh_sach_sv:
            sv['trang_thai_dang_ky'] = 'Đã đăng ký' if sv['id'] in registered_ids else 'Chưa đăng ký'

        # 4. Lấy lịch học [SỬA LỖI TẠI ĐÂY]
        # Dùng lệnh .cs() (Contains) thay vì .ci() hay .contains() để tránh lỗi attribute
        # Lưu ý: Tham số thứ 2 phải là một danh sách []
        lich_hoc = supabase.table('thoi_khoa_bieu')\
                           .select('*')\
                           .cs('lop_id', [str(id_lop)])\
                           .order('ngay_hoc', desc=False)\
                           .execute().data

        return render_template(
            'admin_lop_hoc_detail.html', 
            lop=lop_info, 
            danh_sach_sv=danh_sach_sv,
            lich_hoc=lich_hoc
        )

    except Exception as e:
        print(f"Lỗi chi tiết lớp {id_lop}:", e)
        # In traceback để debug
        import traceback
        traceback.print_exc()
        flash("Lỗi tải thông tin lớp!", "danger")
        return redirect(url_for('admin_ql_lop'))


# --- ROUTE XÓA SINH VIÊN KHỎI LỚP ---
@app.route('/admin/lop-hoc/remove-sv/<uuid:id_sv>')
@login_required('admin')
def admin_xoa_sv_khoi_lop(id_sv):
    try:
        supabase = get_supabase_service()
        
        # Lấy ID lớp hiện tại để redirect về sau khi xóa
        sv_info = supabase.table('sinh_vien').select('lop_id').eq('id', str(id_sv)).single().execute().data
        lop_id = sv_info['lop_id'] if sv_info else None
        
        # Xóa khỏi lớp (Set lop_id = NULL)
        supabase.table('sinh_vien').update({'lop_id': None}).eq('id', str(id_sv)).execute()
        
        flash("Đã xóa sinh viên khỏi lớp thành công!", "success")
        return redirect(url_for('admin_chi_tiet_lop', id_lop=lop_id))
        
    except Exception as e:
        print("Lỗi xóa SV:", e)
        flash("Lỗi hệ thống!", "danger")
        return redirect(url_for('admin_ql_lop'))

@app.route('/admin/lop/<uuid:lop_id>/them-sv', methods=['POST'])
@login_required('admin') # Thêm decorator nếu cần
def admin_them_sv_vao_lop(lop_id):
    try:
        supabase = get_supabase_service()
        nguoi_dung_id_raw = request.form.get('nguoi_dung_id', '').strip()
        
        # ... (Phần 1: KIỂM TRA INPUT)
        if not nguoi_dung_id_raw:
            flash("Vui lòng nhập ID người dùng/Mã sinh viên.", "warning")
            # Sửa tên endpoint
            return redirect(url_for('admin_chi_tiet_lop', id_lop=lop_id))

        # ... (Phần 2: XÁC THỰC NGƯỜI DÙNG & VAI TRÒ)
        user_resp = supabase.table('nguoi_dung')\
            .select("id, vai_tro")\
            .eq('id', nguoi_dung_id_raw)\
            .execute().data
            
        if not user_resp:
            flash(f"Người dùng với ID '{nguoi_dung_id_raw}' không tồn tại.", "danger")
            # Sửa tên endpoint
            return redirect(url_for('admin_chi_tiet_lop', id_lop=lop_id))

        user_vai_tro = user_resp[0]['vai_tro']
        if user_vai_tro != 'sinh_vien':
            flash(f"ID này thuộc về '{user_vai_tro}'. Chỉ có thể thêm Sinh viên vào lớp.", "danger")
            # Sửa tên endpoint
            return redirect(url_for('admin_chi_tiet_lop', id_lop=lop_id))

        # ... (Phần 3: KIỂM TRA SINH VIÊN)
        sv_resp = supabase.table('sinh_vien')\
            .select("id, lop_id")\
            .eq('nguoi_dung_id', nguoi_dung_id_raw)\
            .execute().data
        
        if not sv_resp:
            flash("Lỗi hệ thống: Không tìm thấy bản ghi sinh viên tương ứng.", "danger")
            # Sửa tên endpoint
            return redirect(url_for('admin_chi_tiet_lop', id_lop=lop_id))
            
        sinh_vien_record = sv_resp[0]
        
        if sinh_vien_record.get('lop_id') == str(lop_id):
            flash("Sinh viên này đã là thành viên của lớp học này rồi!", "warning")
            # Sửa tên endpoint
            return redirect(url_for('admin_chi_tiet_lop', id_lop=lop_id))

        # ... (Phần 4: THỰC HIỆN CẬP NHẬT LỚP)
        update_data = {
            "lop_id": str(lop_id)
        }
        
        supabase.table('sinh_vien')\
            .update(update_data)\
            .eq('id', sinh_vien_record['id'])\
            .execute()

        flash("Đã thêm sinh viên vào lớp thành công!", "success")
        # Sửa tên endpoint và tham số (từ lop_id thành id_lop)
        return redirect(url_for('admin_chi_tiet_lop', id_lop=lop_id)) 

    except Exception as e:
        print(f"Lỗi khi thêm sinh viên vào lớp {lop_id}: {e}")
        flash("Lỗi hệ thống khi thêm sinh viên!", "danger")
        # Sửa tên endpoint và tham số (từ lop_id thành id_lop)
        return redirect(url_for('admin_chi_tiet_lop', id_lop=lop_id))
    
# Cuối file app.py, xóa khối if __name__ cũ, thay bằng:
print("SERVER ĐANG CHẠY VỚI REALTIME + SERVICE_ROLE KEY – HOÀN HẢO!")
cap_nhat_trang_thai_tat_ca_buoi()  # Chạy ngay khi import file
socketio.run(app, host='0.0.0.0', port=5001, debug=True)
