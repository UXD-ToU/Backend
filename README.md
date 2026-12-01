# To.U Backend

대표 사진이나 상품 링크로 상품 정보를 분석하는 FastAPI 서버입니다. 사진은 Groq의 이미지 모델로 분석합니다. 서버는 사진과 분석 결과를 영구 저장하지 않습니다. Swagger UI와 로그인 없이 실행됩니다. 토너먼트 후보와 첫 완료 결과는 SQLite에 저장합니다.

## 로컬 실행

Python 3.11 이상이 필요합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:TOU_PRODUCT_HOSTS = "mobile.a-bly.com,m.a-bly.com"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

macOS와 Linux에서는 `./.venv/bin/python`을 사용합니다.

- `TOU_PRODUCT_HOSTS`에는 실제 이용할 쇼핑몰의 신뢰할 수 있는 공개 호스트를 쉼표로 구분해 설정합니다. 기본값은 빈 목록입니다. 상품 링크와 리디렉션 대상에 적용됩니다.
- 회사나 학교 네트워크에서 이미 설정된 HTTP(S) 프록시를 사용해야 한다면 `TOU_USE_ENV_PROXY=true`를 설정하고 서버를 재시작합니다. 기본값은 직접 연결입니다. 이 옵션을 켜면 HTTPX가 표준 프록시 환경변수와 환경의 인증서 설정을 읽습니다.
- 쇼핑몰 조회가 `502`로 실패하면 서버 로그의 `Product page fetch failed`에서 연결 실패 유형, 외부 HTTP 상태 또는 리디렉션 관련 사유를 확인할 수 있습니다.
- `TOU_CORS_ORIGINS`는 필요한 브라우저 출처를 쉼표로 구분해 지정합니다. 기본값은 `http://localhost:5173,http://127.0.0.1:5173`입니다.
- 사진 분석을 사용하려면 서버 실행 전에 `GROQ_API_KEY`를 설정합니다. [Groq 콘솔](https://console.groq.com/keys)
- 이미지 분석 기본 모델은 `qwen/qwen3.8-27b`이며 `TOU_GROQ_VISION_MODEL`로 변경할 수 있습니다.

```powershell
$groqSecret = Read-Host 'Groq API 키' -AsSecureString
$env:GROQ_API_KEY = [System.Net.NetworkCredential]::new('', $groqSecret).Password
conda run --no-capture-output -n tou-backend python -m uvicorn app.main:app
```

## API

`GET /health`는 `{"status":"ok"}`를 반환합니다.

`POST /api/v1/gifts/analyze`는 다음 두 가지 요청을 지원합니다.

| 콘텐츠 유형 | 입력 |
| --- | --- |
| `multipart/form-data` | `image` 필드에 대표 사진 1장. JPEG·PNG·WebP, 최대 3,000,000바이트 |
| `application/json` | `{"url":"https://www.example.com/product"}` |

`200`은 항상 `name`, `brand`, `price`, `imageUrl`을 포함합니다. 확인하지 못한 필드는 `null`입니다.

```json
{"name":"상품명","brand":"브랜드","price":109000,"imageUrl":"https://shop.example.org/photo.jpg"}
```

대표 이미지와 상품명은 JSON-LD에서 우선 찾고, 링크 요청에서는 공개 Open Graph 태그로 보완합니다. 에이블리 상품 링크도 메타태그에서 확인한 값만 반환합니다.

가격은 페이지의 JSON-LD `Product` 또는 `ProductGroup`에서 **해당 상품의 확인된 원화 가격 중 최저가**를 사용합니다. 재고 유무와 관계없이 상품과 옵션의 가격을 비교하며, `AggregateOffer.lowPrice`도 포함합니다. 링크 요청에서는 원화 `product:price:amount` 메타태그의 가격도 비교합니다. 브라우저 렌더링을 활성화하면 렌더링된 상품 메타데이터도 확인합니다.

사진 요청은 Groq에 대표 사진 한 장을 전달합니다. 모델이 사진에서 식별한 상품명과 브랜드를 반환하며, 가격은 사진 속 해당 상품의 원화 가격 중 최저가를 사용합니다. 웹 상품 검색은 수행하지 않으며 `imageUrl`은 `null`입니다.

오류 응답의 형태는 `{"code":"INVALID_URL","message":"상품 링크를 다시 확인해 주세요."}`입니다.

| HTTP | 코드 |
| --- | --- |
| 400 | `INVALID_URL`, `INVALID_IMAGE`, `INVALID_REQUEST` |
| 502 | `PRODUCT_PAGE_UNAVAILABLE`, `ANALYSIS_FAILED` |
| 503 | `ANALYSIS_FAILED` (Groq 키 미설정) |
| 504 | `ANALYSIS_TIMEOUT` |

페이지 조회와 Groq를 포함한 분석 전체에 15초 제한을 적용합니다.

## 테스트

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

테스트에서는 Groq와 쇼핑몰 응답을 모의하므로 외부 API 키 없이 실행할 수 있습니다.

### 링크에 상품 정보가 부족할 때

Playwright의 Chromium으로 상품 페이지를 열어 자바스크립트가 렌더링한 HTML을 한 번 더 읽습니다.
일반 HTML 조회가 403을 반환하면 Chromium에서도 같은 페이지를 조회합니다. 브라우저 요청도 거부되면
기존 오류를 반환합니다. 브라우저에서 읽을 수 있는 공개 페이지의 텍스트로 Groq가 누락된 상품명,
브랜드, 원화 가격을 보완합니다. 대표 이미지는 HTML의 상품 메타데이터에서 가져옵니다.

Windows PowerShell에서 서버를 실행하는 터미널에 입력하세요.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install chromium
$env:TOU_PRODUCT_HOSTS = 'mobile.a-bly.com,m.a-bly.com,www.musinsa.com'
$env:TOU_BROWSER_RENDER = 'true'
$groqSecret = Read-Host 'Groq API 키' -AsSecureString
$env:GROQ_API_KEY = [System.Net.NetworkCredential]::new('', $groqSecret).Password
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Groq 기본 모델은
`llama-3.3-70b-versatile`이며 `TOU_GROQ_MODEL`로 변경할 수 있습니다.
Groq 키 없이 실행하면 브라우저와 HTML 파서로 확인한 필드만 반환합니다.
브라우저는 기본값으로 꺼져 있으며 Chromium 샌드박스를 지원하는 환경에서 활성화하세요.
상품 페이지 렌더링에 필요한 스크립트나 API 호스트는 신뢰할 수 있는 공개 호스트에 한해
`TOU_BROWSER_RESOURCE_HOSTS`에 쉼표로 구분해 추가할 수 있습니다.

### 무신사 상품 링크

`TOU_PRODUCT_HOSTS`에 `www.musinsa.com`을 추가하고 `TOU_BROWSER_RENDER=true`로 실행하면
`https://www.musinsa.com/products/<상품번호>` 형태의 공개 링크는 일반 HTML에서 상품 정보를
찾았더라도 Chromium으로 렌더링한 메타데이터를 추가 확인합니다. 상품명·브랜드·대표 이미지는
렌더링된 값으로 보완하고, 가격은 양쪽에서 확인된 해당 상품의 원화 가격 중 최저가를 반환합니다.
무신사 링크는 상품 메타데이터를 사용하며 Groq 키가 필요하지 않습니다. 쿠폰이나 회원별 결제가는
계산하지 않습니다. Chromium에서 메타데이터를 확인할 수 없으면 일반 HTML에서 확인된 값을 사용합니다.

Linux에서 Chromium과 실행에 필요한 시스템 라이브러리를 함께 설치하려면
`python -m playwright install --with-deps chromium`을 실행하세요.


## Bright Data Web Scraper API (optional)

Render Environment: BRIGHT_DATA_API_KEY, BRIGHT_DATA_MUSINSA_COLLECTOR_ID, BRIGHT_DATA_ABLY_COLLECTOR_ID, BRIGHT_DATA_ZIGZAG_COLLECTOR_ID (if created), BRIGHT_DATA_COUPANG_DATASET_ID, BRIGHT_DATA_NAVER_DATASET_ID.
Keep GROQ_API_KEY and TOU_CORS_ORIGINS. Add exact approved hosts to TOU_PRODUCT_HOSTS, including applink.a-bly.com for ABLY short links. Collector IDs take precedence over dataset IDs. Known tracking parameters are removed from recognized URLs only; variant parameters remain. Custom collectors must accept url and return one JSON product record. Dataset API uses /scrape, with snapshot polling if returned. Custom API uses /dca/trigger and /dca/dataset. Bright Data deadline is 65 seconds; other analysis retains 15 seconds. Frontend link deadline must exceed backend deadline. No automatic second paid job is triggered after a failure. Missing fields remain null. Live response schemas, collector pending responses and deployment timeouts require verification. Existing endpoint is public; configure provider spending limits and authentication/rate limiting before paid public use. Use permitted public product data only.


## Snowchat / BAZE Gateway

Set SNOWCHAT_API_KEY and SNOWCHAT_BASE_URL=https://factchat-cloud.mindlogic.ai/v1/gateway in Render. SNOWCHAT_LINK_MODEL is optional (default gpt-6.2-sol); SNOWCHAT_VISION_MODEL remains claude-haiku-5-5. Link analysis retrieves one exact product page via Exa Contents, then extracts with strict JSON Schema via Chat Completions. If parsing, provider support, or field completeness fails, Claude Sonnet 5 forced tool output is tried once, subject to the total 65-second link deadline. Each extractor has a 25-second cap. Authentication, quota and policy errors do not trigger another paid call. Exa page URL and price evidence are checked; partial fields may be null. Exa Contents requests extras.imageLinks=5. Link responses include imageUrls (up to five distinct HTTPS candidates) and the backward-compatible imageUrl (first candidate or null). Musinsa candidates require the msscdn host and matching product ID in the URL path; common decorative images are excluded. Other shops use filename-based filtering, not guaranteed product identification. Missing images never fail text extraction. No extra model call; Exa extras availability and cost require live verification. Existing image analysis and response DTO are unchanged. Logs record provider stage and timing without credentials or raw page content. Actual model schema/tool support and live product coverage require verification. Public deployment needs access controls and budget limits.

## 공유 토너먼트

공유 링크에는 추측하기 어려운 토너먼트 ID가 포함됩니다. 링크를 가진 방문자는 로그인 없이 후보를 열고 토너먼트에 참여할 수 있습니다. 첫 완료 결과만 만든 사람의 최근 토너먼트에 표시되며, 이후 방문자는 각자 토너먼트를 진행할 수 있습니다. 공유 화면에 나타나는 후보의 상품명, 가격, 대표 사진만 전송합니다.

| 요청 | 동작 |
| --- | --- |
| `POST /api/v1/tournaments` | `candidates`에 선택 순서대로 2~16개의 `{id, name, price, image}`를 보내 공유 ID 생성 |
| `GET /api/v1/tournaments/{id}` | 후보와 첫 우승 후보 ID(`winnerId`) 조회 |
| `GET /api/v1/tournaments/{id}/status` | 첫 우승 후보 ID만 조회 |
| `POST /api/v1/tournaments/{id}/finish` | 대결 순서대로 고른 후보 ID를 `choices`에 보내 우승 결과 제출. 응답의 `winnerId`는 해당 참가자의 결과이며 `firstWinnerId`는 처음 저장된 결과 |

후보는 선택 순서대로 두 개씩 대결하며, 홀수 라운드의 마지막 후보는 다음 라운드로 진출합니다. 대표 사진은 HTTP(S) 주소 또는 JPEG·PNG·WebP 데이터 URL을 허용합니다. 서버는 외부 사진 주소를 조회하지 않습니다.

배포 시 `TOU_TOURNAMENT_DB`를 재시작 뒤에도 유지되는 쓰기 가능한 볼륨의 파일 경로로 설정하고, 같은 DB 파일을 쓰는 인스턴스에서 서비스하세요. 기본값은 `data/tournaments.sqlite3`입니다. 프론트엔드에 해당 서버의 `VITE_API_BASE_URL`을 지정하고 백엔드의 `TOU_CORS_ORIGINS`에 배포된 프론트 출처를 추가해야 외부 공유 링크가 동작합니다.
