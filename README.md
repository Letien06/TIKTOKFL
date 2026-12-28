# Nhịp · Lịch TikTok cá nhân

Web tiếng Việt chạy trên Ubuntu với Python 3.10+, SQLite và systemd. Nhập nhiều username hoặc đường dẫn hồ sơ, cách nhau bằng khoảng trắng, dấu phẩy hoặc xuống dòng. Tối đa 100 ID và 2 lượt đồng thời. Mỗi lượt cách nhau ít nhất 15 phút, có thể lâu hơn theo yêu cầu từ dịch vụ.

## Cài đặt

Repo chỉ chứa bảng điều khiển và bộ lập lịch. Cần bản fl.py tương thích của bạn để cung cấp Tik, LeofameTik và các hàm xử lý phản hồi mà worker.py dùng. Chỉ dùng mã đã kiểm tra và được phép sử dụng. Tệp fl.py và gói cài đặt chứa nó được loại khỏi Git.

Trong thư mục repo trên máy cá nhân, chạy các lệnh sau khi thay PORT, HOST và đường dẫn bằng giá trị thực. Kiểm tra khóa SSH của máy chủ trước khi đăng nhập.

~~~sh
python pack.py "/path/to/fl.py"
scp -P PORT nhip.tar.gz root@HOST:/root/
ssh -t -p PORT -L 127.0.0.1:8765:127.0.0.1:8765 root@HOST "mkdir -p /root/nhip-src && cd /root/nhip-src && tar xzf /root/nhip.tar.gz && bash install.sh"
~~~

VPS cần python3-venv, curl và systemd. Trình cài đặt tạo môi trường riêng ở /opt/nhip và dịch vụ nhip. Mở http://127.0.0.1:8765 khi kết nối SSH đang hoạt động. Đóng kết nối vẫn giữ lịch trên VPS. Lần sau mở lại bằng lệnh sau.

~~~sh
ssh -N -p PORT -L 127.0.0.1:8765:127.0.0.1:8765 root@HOST
~~~

## Quyền truy cập và dữ liệu

Web chỉ lắng nghe trên loopback và dựa vào SSH để kiểm soát truy cập từ xa. Chỉ dùng trên máy cá nhân và VPS riêng. Không chuyển tiếp ra Internet. ID được gửi tới dịch vụ đã chọn. Không nhập mật khẩu hoặc cookie. Khi gặp yêu cầu xác minh, lịch của ID sẽ tạm dừng. Nút Tiếp tục chỉ bật lại lịch, không chuyển phiên xác minh từ trình duyệt sang VPS. Số lượt phản ánh số lần chạy, không đảm bảo thay đổi trên tài khoản.

## Quản lý

- Dữ liệu nằm trong /var/lib/nhip/jobs.sqlite.
- Xem trạng thái bằng systemctl status nhip và nhật ký bằng journalctl -u nhip -n 30.
- Dừng lịch bằng systemctl disable --now nhip.
- Kiểm tra ngoại tuyến bằng python -m unittest test_worker. Bài thử dùng module giả cho cả ba dịch vụ.
