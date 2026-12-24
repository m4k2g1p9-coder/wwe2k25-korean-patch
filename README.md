# WWE 2K25 한글패치

WWE 2K25(Steam 빌드 20915020)의 화면 문자열을 한국어로 바꾸고 한글 글꼴을 넣는 비공식 패치입니다.

이 저장소에는 게임 데이터가 들어 있지 않습니다. 설치 스크립트가 설치하는 PC의 게임 파일을 읽어 그 자리에서 한국어 문자열표와 한글 글꼴 팩을 만든 뒤 게임에 적용합니다. 그래서 정품 게임이 설치되어 있어야 합니다.

## 설치

1. [Releases](../../releases)에서 최신 zip을 받아 압축을 풉니다. 또는 저장소를 그대로 내려받아도 됩니다.
2. 게임을 종료합니다.
3. `설치.bat`을 실행하면 설치 창이 열립니다. Steam 라이브러리에서 게임 폴더를 먼저 찾고, 찾지 못하면 [찾아보기]로 `WWE2K25_x64.exe`가 있는 폴더를 직접 고릅니다. 폴더를 확인한 뒤 [설치]를 누릅니다.
   - 찾지 못하면 PowerShell에서 실행합니다:
     `powershell -ExecutionPolicy Bypass -File install.ps1 -GameDir "게임 폴더"`
4. 게임 언어는 영어(English)로 두고 플레이합니다.

설치는 몇 분 걸리며, 다음 순서로 진행됩니다.
- 게임 파일이 원본 상태인지 확인
- 한국어 문자열표와 한글 글꼴 생성
- bakedfile03 / 01 / 62.cak 패치
- 설치 결과 확인

설치 중 임시 파일로 약 400MB, 게임 파일 증가분으로 약 700MB의 여유 공간이 필요합니다. 백업은 게임 폴더의 `_KoreanPatch_backup`에 저장됩니다.

## 제거

`복원.bat`을 실행해 [원상복구]를 누르거나, Steam에서 **설치된 파일 > 게임 파일 무결성 확인**을 실행합니다.

## 필요 조건

- Windows, Steam판 WWE 2K25 (빌드 20915020)
- Python 3.8 이상 ([python.org](https://www.python.org/downloads/) 설치본 또는 `py` 런처). 추가 패키지는 필요 없습니다.
- 게임 파일이 원본 상태여야 합니다. 다른 버전이거나 다른 모드로 같은 파일이 바뀌어 있으면 설치를 중단합니다.
- Steam 업데이트나 무결성 확인 뒤에는 패치가 지워지므로 다시 설치해야 합니다. 게임 버전이 바뀌면 이 패치는 맞지 않습니다.

## 내용

- **문자열표** `Sdb/ENG.sdb`: bakedfile03 최신판 96,992개, bakedfile01 이전판 94,957개 문자열을 한국어로 바꿉니다.
  - 번역문은 `data/ko_03.jsonl`, `data/ko_01.jsonl`에 `[행 번호, 문자열 ID, 한국어]` 형식으로 들어 있습니다.
- **한글 글꼴**: [Noto Sans KR](fonts/OFL.txt)(SIL Open Font License 1.1)을 게임의 Slug 글꼴 형식으로 변환합니다.
  - 37개 글꼴 팩의 대체 글꼴 2순위에 넣습니다.
  - 굵기 4종: Regular 400 / Medium 500 / Bold 700 / Black 900.
  - 한글 음절 2,352자, 호환 자모 51자, 문장부호 16자가 들어갑니다.
- 만들어진 파일은 모두 SHA-256으로 확인합니다(`data/manifest.tsv`, `data/fonts.tsv`). 그래서 어느 PC에서 설치해도 테스트한 것과 같은 파일이 들어갑니다.

## 알려진 제한

- 기술명·직무명 등 JSFB 게임 데이터, 약관 문서, 이미지 속 글자, 음성은 번역하지 않습니다.
- 외곽선(스트로크) 효과가 들어가는 제목 글꼴에서는 한글에 외곽선 두께가 적용되지 않습니다.

## 구성

| 경로 | 내용 |
|---|---|
| `install.ps1`, `설치.bat` | 설치 |
| `restore.ps1`, `복원.bat` | 제거(백업으로 복원) |
| `tools/kobuild.py` | 게임 파일로 패치 파일 생성 |
| `tools/build_hangul_slug.py`, `ttf_outline.py`, `slugfont.py`, `slugtex.py`, `fntm.py` | Slug 글꼴 변환 |
| `tools/cakelib.py`, `cakepatch.py`, `oodle.py`, `kopatch_check.py` | 게임 아카이브(.cak) 읽기·패치·확인 |
| `data/` | 번역문, 글자 목록, 확인용 해시 |
| `fonts/` | Noto Sans KR 가변 글꼴과 라이선스 |

Oodle 압축 해제·압축에는 게임 폴더에 들어 있는 `oo2core_9_win64.dll`을 사용합니다.

## 라이선스와 고지

- 이 패치는 2K, Visual Concepts, WWE와 관계없는 비공식 팬 번역입니다. WWE 2K25와 관련 상표는 각 소유자의 것입니다.
- Noto Sans KR © 2014-2021 Adobe, SIL Open Font License 1.1 (`fonts/OFL.txt`). 변환된 한글 글꼴도 같은 라이선스를 따릅니다.
