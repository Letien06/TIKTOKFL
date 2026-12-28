# Nhịp · Lịch TikTok cá nhân

ID mới chỉ dùng TikFollowers. Nút Xác minh mở trang TikFollowers trong cửa sổ hoặc tab riêng vì dịch vụ chặn nhúng chéo nguồn. Các lịch đã có vẫn được giữ.

Web tiếng Việt chạy trên Ubuntu với Python 3.10+, SQLite và systemd. Nhập nhiều username hoặc đường dẫn hồ sơ, cách nhau bằng khoảng trắng, dấu phẩy hoặc xuống dòng. Tối đa 100 ID và 2 lượt đồng thời. Mỗi lượt cách nhau ít nhất 15 phút, có thể lâu hơn theo yêu cầu từ dịch vụ.

## Cài đặt

Repo riêng tư đã bao gồm fl.py gốc. Trên VPS Ubuntu, dùng tài khoản root và token GitHub chỉ đọc nội dung của repo này. Dán token khi Git hỏi mật khẩu. Không ghi token trong URL hoặc lịch sử lệnh.

~~~sh
cd /root &&
git -c credential.helper= clone https://Letien06@github.com/Letien06/TIKTOKFL.git &&
cd TIKTOKFL &&
bash install.sh
~~~

Cập nhật khi đã cài từ repo

~~~sh
cd /root/TIKTOKFL &&
git -c credential.helper= pull --ff-only &&
bash install.sh
~~~

VPS cần python3-venv, curl và systemd. Trình cài đặt tạo môi trường riêng ở /opt/nhip và dịch vụ nhip. Mở http://127.0.0.1:8765 khi kết nối SSH đang hoạt động. Đóng kết nối vẫn giữ lịch trên VPS. Mở đường hầm từ máy cá nhân bằng lệnh sau, thay PORT và HOST theo thông tin VPS.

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
