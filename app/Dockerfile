FROM ghcr.io/home-assistant/qemuarm-64-homeassistant:2026.12.2
WORKDIR /opt/hiigge_pi2501
COPY snow/ ./snow/
COPY run.py ./run.py
HEALTHCHECK --interval=25s --timeout=6s --start-period=30s --retries=3 CMD ["/usr/local/bin/python", "-IB", "-c", "import time,sys,pathlib; age=time.monotonic()-float(pathlib.Path(\"/tmp/hiigge-loop\").read_text()); sys.exit(0 if 0<=age<155 else 1)"]
ENTRYPOINT ["/usr/local/bin/python", "-E", "-s", "-B", "-u", "/opt/hiigge_pi2501/run.py"]
CMD []
