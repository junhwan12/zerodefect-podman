# DEV AI 설명과 이미지 보존 운영

## 배포 구성

- DEV x86_64의 Ivy Bridge CPU용 Ollama 0.40.22. 공식 Linux amd64 아카이브 SHA-256은 `6145ff43ff5238ad5ff4ddec271f45ab87e6f068dd6be8c288b95417e78c4bc2`다. 체크섬을 확인한 실행 파일과 CPU 라이브러리는 `/opt/zerodefect-llm/ollama-0.40.22`에 있다. 이 경로와 모델 볼륨을 보존한다.
- CPU 컨테이너는 기존 Python 기반 이미지를 사용한다. 호스트 공개 포트 없이 DEV 네트워크의 ollama 별칭을 사용한다. 클라우드 비활성, 동시 생성 1개, CPU 1.5개, 메모리 1800 MiB로 제한한다. `compose.cpu.yaml`은 해당 컨테이너가 없을 때 같은 조건으로 복구하는 구성이다. 기존 전체 GPU 포함 이미지 설치 스크립트를 중복 실행하지 않는다.
- 모델은 `zerodefect-ollama-models` 볼륨의 qwen3:0.6b 하나다. 기존 컨테이너 복구는 `sudo podman start zerodefect-llm`으로 한다. 컨테이너가 없고 호스트 CPU 파일과 볼륨이 있으면 저장소 루트에서 `sudo podman compose -f deploy/podman/llm/compose.cpu.yaml up -d`를 실행한다. `sudo podman exec zerodefect-llm /opt/ollama/bin/ollama list`로 확인한다.
- API는 기존 API Compose, source, folder, llm 순으로 적용한다. 서버의 `sudo python3 /opt/zerodefect-llm/compose_api.py`는 적용 전 비교만 한다. 검사 중단이 없는 시점에만 --apply를 사용한다. 롤백은 자동 검증되지 않았다. 복구가 필요한 경우 기존 세 구성 파일과 백업을 대조하고 승인된 점검 시간에 처리한다. 기존 이미지, 모델 캐시, NFS 원본, 사본 볼륨, DB, 인증 마운트를 보존한다. 모델 로딩 후 /api/health의 두 모델 플래그와 /api/ready를 확인한다.
- 로그인 사용자는 AI 보조에서 참고 LOT 또는 요청 ID를 지정한다. 근거 자료 조회는 LLM을 호출하지 않는다. 서버가 다시 조회한 정보만 전송한다. 작은 모델은 문장이나 수치를 잘못 생성할 수 있으므로 검토와 승인에는 DB 근거를 사용한다.

## 보호와 점검

- DEV에는 016 스키마가 이미 있다. 017은 정리 감사 테이블만 추가한다. 기존 DB에 016을 재실행하지 않는다. 운영 검사 API의 이미지 보관 진입점은 image_retention.py에서 retention_policy.py로 위임한다.
- 조회 전용 점검은 `sudo podman exec zerodefect-dev-api_api_1 python retention_policy.py`로 한다. JSON에서 input은 폴더 작업 UUID, copy는 요청 UUID다. 인식하지 못한 파일을 임의로 탐색해 삭제하지 않는다. 등록되지 않은 파일은 후보 합계에 포함되지 않는다.
- 정상 10분, 불량 120분이다. 일반 건은 검사 완료 기록과 연결된 작업 완료 중 늦은 시각을 사용한다. 재검토 후에는 reviewed_at과 최종 판정을 사용한다. 7일 초과 미처리 건은 플랫폼 관리자 사용자 관리 화면에서 경고한다. 재학습 지정, 대기, 취소, 처리 중, 재시도, 상태 미상은 보호한다. 최종 실패는 5회 종료 및 재시도 시각 없음, 실패 사본과 작업 연결이 확인되는 경우에만 마지막 실패 시각부터 24시간을 계산한다.
- 원본은 단일 작업 연결, LOT·계정·경로·해시, 사본과 원본 실물, 공유 보호 여부를 확인한다. 원본 검증 전 연결된 사본은 input_first로 보류한다. 동일 해시의 다른 보호 기록은 shared_hold다. 파일 수정 시각을 보관 기준으로 사용하지 않는다.
- DEV는 systemd 타이머와 flock으로 중복 실행을 막는다. 시작 20초 후부터 5분 간격으로 컨테이너의 retention_policy.report를 읽기 전용으로 실행하고 후보별 새 트랜잭션에서 apply_one으로 재검증한다. 원본부터 처리하며 연결된 사본은 다음 주기에 다시 심사한다. DB 장애나 불일치 시 보류하고 .retention- 파일은 수동 대조한다. 파일 삭제와 DB 커밋 사이 장애는 감사 기록과 실물을 대조한다.

## DEV 운영

NFS /mnt/zerodefect-input은 /folder-input으로 연결된다. 사본은 로컬 Podman 볼륨 zerodefect-inspection-images의 /inspection-images/images에 저장된다. LOT와 folder_jobs.response의 id로 inference_requests 및 inspection_images.request_id를 대조한다. 삭제 후에는 DB 이력과 image_retention_events로 추적한다.

저장소 루트에서 NFS 주소와 API 컨테이너 이름이 유닛과 같은지 확인하고 설치한다. 타이머를 켜면 실제로 삭제한다.

```sh
sudo install -D -m644 scripts/retention_batch.py /usr/local/libexec/zerodefect/retention_batch.py
sudo restorecon /usr/local/libexec/zerodefect/retention_batch.py
sudo install -m644 deploy/podman/retention/zerodefect-retention.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now zerodefect-retention.timer
sudo journalctl -u zerodefect-retention.service -g 'dry_run|result'
```

예약 중단은 `sudo systemctl disable --now zerodefect-retention.timer`로 한다. 진행 중인 작업은 종료를 기다린다. 삭제 파일은 타이머 중단이나 DB 복원만으로 복원되지 않는다.

## 2026-12-16 DEV 검증

22:25:16 UTC 첫 기동은 표준 입력 권한 문제로 실행 전 중단됐다. 실행 파일 설치 경로를 변경한 뒤 22:25:54 예약에서 원본 1건은 공유 보호, 사본 24건은 삭제(5,085,800바이트), 67건은 보호(미만료 64, 재검토 2, 원본 우선 1), 실패 0건이었다. 검사 247건, 감사 로그 2건 유지, 삭제 이벤트 24건을 확인했다. 보관 덤프를 격리 PostgreSQL에 복원해 검사 247건을 확인했다. 전체 시스템과 이미지 복구는 미검증이다.

GitHub Actions는 main 대상 PR과 push 및 수동 실행 설정을 확인했다. deploy.yaml은 push: false다. 이번 브랜치의 CI 성공, 레지스트리 게시, STAGE 배포와 종단 검증은 확인하지 않았다.

후속 후보는 MQTT/FakeIoT, 자동 확장, DB 이중화, GPU 재학습 자동화, 자동 LOT 전환, 검사 사본 NFS 이전이다.
