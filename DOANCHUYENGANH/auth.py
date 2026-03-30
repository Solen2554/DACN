# auth.py – ĐĂNG NHẬP CHUẨN, FIX LỖI LIST/DICT, KHÔNG STRIP MẬT KHẨU
from flask import Blueprint, render_template, request, redirect, url_for, session, flash
import hashlib
import os
from supabase import create_client

auth_bp = Blueprint('auth', __name__, template_folder='templates')


def get_supabase_service():
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

    if not url or not key:
        raise Exception("Thiếu SUPABASE_URL hoặc SUPABASE_SERVICE_ROLE_KEY trong .env!")

    print("DEBUG KEY LENGTH:", len(key))

    return create_client(url, key)


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')  # KHÔNG strip mật khẩu

        if not username or not password:
            flash("Vui lòng nhập đủ thông tin!", "danger")
            return redirect(url_for('auth.login'))

        try:
            supabase = get_supabase_service()

            resp = supabase.table("nguoi_dung") \
                .select("id, ten_dang_nhap, mat_khau, vai_tro, trang_thai") \
                .eq("ten_dang_nhap", username) \
                .eq("trang_thai", "Hoạt động") \
                .execute()

            # FIX QUAN TRỌNG: Supabase Python luôn trả LIST
            if not resp.data:
                flash("Tài khoản không tồn tại hoặc bị khóa!", "danger")
                return redirect(url_for('auth.login'))

            user = resp.data[0]   # LẤY PHẦN TỬ ĐẦU TIÊN

            hashed_input = hashlib.sha256(password.encode('utf-8')).hexdigest()

            if hashed_input != user["mat_khau"]:
                flash("Sai mật khẩu!", "danger")
                return redirect(url_for('auth.login'))

            # LƯU SESSION
            session["user_id"] = user["id"]
            session["username"] = user["ten_dang_nhap"]
            session["vai_tro"] = user["vai_tro"]
            session["logged_in"] = True

            flash(f"Chào mừng {user['ten_dang_nhap']}!", "success")

            if user["vai_tro"] == "sinh_vien":
                return redirect(url_for('dashboard_sinhvien'))
            elif user["vai_tro"] == "giang_vien":
                return redirect(url_for('dashboard_giangvien'))
            else:
                return redirect(url_for('admin_dashboard'))

        except Exception as e:
            print("Lỗi đăng nhập:", e)
            flash("Lỗi hệ thống!", "danger")
            return redirect(url_for('auth.login'))

    return render_template('login.html')

@auth_bp.route('/logout')
def logout():
    session.clear()
    flash("Đăng xuất thành công!", "success")
    return redirect(url_for('auth.login'))