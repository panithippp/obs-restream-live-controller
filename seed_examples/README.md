# seed_examples

Examples only (invented data). The app starts completely empty without any of these files.

- `plan.csv` – empty plan (header only). Real nights are created in the GUI (tab "แผน/Plan") and saved in your data folder.
- `video_locations.csv` – example folders for videos and covers. Use the GUI (ตั้งค่า → ที่เก็บวิดีโอ) instead of editing by hand.
- `../tests/fixtures/sample_stream_list.xlsx` – invented tape list with the same columns as a real `stream_list.xlsx`
  (regenerate with `python3 tests/fixtures/make_sample_stream_list.py`). You do not need a spreadsheet: add tapes in the GUI (ฐานข้อมูลเทป).
