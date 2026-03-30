# api_client.py – TẬP TRUNG, ỔN ĐỊNH, AN TOÀN, XỬ LÝ LỖI HOÀN HẢO
import requests
import logging
from typing import Optional, Dict, Any

# Cấu hình logging để dễ debug
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# LẤY URL TỪ BIẾN MÔI TRƯỜNG HOẶC TỪ app.py
try:
    from app import RECOGNITION_SYSTEM_URL
    BASE_URL = RECOGNITION_SYSTEM_URL.rstrip("/")
except ImportError:
    # Nếu chạy riêng file này để test
    BASE_URL = "http://192.168.1.100:8000"  # Thay bằng IP thật của server nhận diện

# Timeout kết nối (giảm lỗi treo)
TIMEOUT = 15

def _handle_response(response: requests.Response, action: str) -> Dict[Any, Any]:
    """Xử lý response chung – trả về dict dễ dùng"""
    try:
        if response.status_code in [200, 201]:
            return {"success": True, "data": response.json()}
        else:
            error_msg = response.text or response.reason
            logger.error(f"API {action} thất bại: {response.status_code} - {error_msg}")
            return {"success": False, "error": f"Lỗi {response.status_code}: {error_msg}"}
    except requests.exceptions.RequestException as e:
        logger.error(f"Kết nối API {action} lỗi: {e}")
        return {"success": False, "error": "Không kết nối được server nhận diện!"}
    except ValueError:
        return {"success": False, "error": "Server trả về dữ liệu không hợp lệ!"}


def register_face(image_base64: str, sinh_vien_id: str) -> Dict:
    """Sinh viên gửi yêu cầu đăng ký khuôn mặt"""
    try:
        response = requests.post(
            f"{BASE_URL}/face_management/register_face",
            json={
                "image": image_base64,
                "sinh_vien_id": str(sinh_vien_id)
            },
            timeout=TIMEOUT
        )
        return _handle_response(response, "register_face")
    except Exception as e:
        logger.error(f"Lỗi register_face: {e}")
        return {"success": False, "error": str(e)}


def get_pending_faces() -> Dict:
    """Lấy danh sách yêu cầu chờ duyệt"""
    try:
        response = requests.get(f"{BASE_URL}/face_management/pending", timeout=TIMEOUT)
        return _handle_response(response, "get_pending_faces")
    except Exception as e:
        logger.error(f"Lỗi get_pending_faces: {e}")
        return {"success": False, "error": str(e)}


def approve_face(face_id: str, giang_vien_id: str) -> Dict:
    """Giảng viên duyệt khuôn mặt"""
    try:
        response = requests.post(
            f"{BASE_URL}/face_management/{face_id}/approve",
            json={"giang_vien_id": str(giang_vien_id)},
            timeout=TIMEOUT
        )
        return _handle_response(response, "approve_face")
    except Exception as e:
        logger.error(f"Lỗi approve_face: {e}")
        return {"success": False, "error": str(e)}


def reject_face(face_id: str, giang_vien_id: str, reason: str = "Ảnh không rõ") -> Dict:
    """Giảng viên từ chối khuôn mặt"""
    try:
        response = requests.post(
            f"{BASE_URL}/face_management/{face_id}/reject",
            json={
                "giang_vien_id": str(giang_vien_id),
                "reason": reason
            },
            timeout=TIMEOUT
        )
        return _handle_response(response, "reject_face")
    except Exception as e:
        logger.error(f"Lỗi reject_face: {e}")
        return {"success": False, "error": str(e)}


def get_attendance_report(schedule_id: str) -> Dict:
    """Lấy báo cáo điểm danh theo buổi học"""
    try:
        response = requests.get(f"{BASE_URL}/attendance/schedule/{schedule_id}/report", timeout=TIMEOUT)
        return _handle_response(response, "get_attendance_report")
    except Exception as e:
        logger.error(f"Lỗi get_attendance_report: {e}")
        return {"success": False, "error": str(e)}


def get_attendance_stats(schedule_id: str) -> Dict:
    """Lấy thống kê điểm danh"""
    try:
        response = requests.get(f"{BASE_URL}/attendance/schedule/{schedule_id}/stats", timeout=TIMEOUT)
        return _handle_response(response, "get_attendance_stats")
    except Exception as e:
        logger.error(f"Lỗi get_attendance_stats: {e}")
        return {"success": False, "error": str(e)}


def manual_attendance(sinh_vien_id: str, schedule_id: str) -> Dict:
    """Điểm danh thủ công (giảng viên dùng)"""
    try:
        response = requests.post(
            f"{BASE_URL}/attendance/manual",
            json={
                "sinh_vien_id": str(sinh_vien_id),
                "schedule_id": str(schedule_id)
            },
            timeout=TIMEOUT
        )
        return _handle_response(response, "manual_attendance")
    except Exception as e:
        logger.error(f"Lỗi manual_attendance: {e}")
        return {"success": False, "error": str(e)}