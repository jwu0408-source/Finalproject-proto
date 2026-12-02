"""채점 엔진이 쓰는 경로 (coding_lab/app/config.py 중 엔진이 쓰던 두 값만). 나머지 설정은 config/settings.yaml."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
PROBLEMS_PATH = ROOT / "data" / "problems.json"
CACHE_DIR = ROOT.parents[2] / "cache"          # 채점 하네스 임시 파일 (C:\big21\interview\cache)
