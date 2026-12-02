name: Daily Intel Digest

on:
  schedule:
    - cron: "0 23 * * *"   # UTC 23:00 = 北京时间 次日 07:00
  workflow_dispatch: {}      # 允许手动触发

jobs:
  run:
    runs-on: ubuntu-latest

    steps:
      - uses: actions/checkout@v6

      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
          cache: "pip"

      - run: pip install -r requirements.txt

      - run: python daily_digest.py
        env:
          SUPABASE_URL: ${{ secrets.SUPABASE_URL }}
          SUPABASE_KEY: ${{ secrets.SUPABASE_KEY }}
          LLM_API_KEY: ${{ secrets.LLM_API_KEY }}
          LLM_BASE_URL: ${{ secrets.LLM_BASE_URL }}
          WECOM_WEBHOOK: ${{ secrets.WECOM_WEBHOOK }}  # 👈 新增了这一行
