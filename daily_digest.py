name: daily-push

on:
  schedule:
    - cron: "0 0 * * *"
  workflow_dispatch:
    inputs:
      force_push:
        description: "强制忽略已推送去重并发送测试(true/false)"
        required: false
        default: "false"

concurrency:
  group: daily-push
  cancel-in-progress: false

jobs:
  daily:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - name: Cache HuggingFace models
        uses: actions/cache@v4
        with:
          path: ~/.cache/huggingface
          key: hf-${{ runner.os }}-${{ hashFiles('requirements.txt') }}
          restore-keys: |
            hf-${{ runner.os }}-
      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install -r requirements.txt
      - name: Run daily digest and push
        env:
          WECOM_WEBHOOK: ${{ secrets.WECOM_WEBHOOK }}
          DEEPSEEK_API_KEY: ${{ secrets.DEEPSEEK_API_KEY }}
          SUPABASE_URL: ${{ secrets.SUPABASE_URL }}
          SUPABASE_KEY: ${{ secrets.SUPABASE_KEY }}
          SITE_URL: ${{ secrets.SITE_URL || 'https://feng-aieditor.streamlit.app' }}
          HF_TOKEN: ${{ secrets.HF_TOKEN }}
          PYTHONPATH: ${{ github.workspace }}
          FORCE_PUSH: ${{ github.event.inputs.force_push || 'false' }}
        run: python -u daily_digest.py
      - name: Notify WeCom on failure
        if: failure()
        run: |
          curl -s -X POST "${{ secrets.WECOM_WEBHOOK }}" \
            -H 'Content-Type: application/json' \
            -d '{"msgtype":"markdown","markdown":{"content":"### ❌ 每日推送任务失败\n> 请查看 GitHub Actions 日志：${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}"}}'
