# Video workflows

## bili-vietsub
Tải video Bilibili, che toàn bộ chữ Trung (sub + remark) bằng blur, dịch sang tiếng Việt và chèn sub Việt.

- Quy trình: [bili-vietsub/SKILL.md](bili-vietsub/SKILL.md)
- Script: `bili-vietsub/bilisub.py` (`doctor`, `download`, `ocr`, `render`)

Cài đặt:
```
winget install Gyan.FFmpeg
python -m pip install -U yt-dlp rapidocr-onnxruntime opencv-python-headless
python bili-vietsub/bilisub.py doctor
```

Mỗi lần chạy tạo một thư mục mới trong `projects/` (thư mục này không đưa lên git).
