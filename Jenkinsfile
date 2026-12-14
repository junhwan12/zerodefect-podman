pipeline {
    agent { label 'buildah' }

    options {
        timestamps()
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timeout(time: 60, unit: 'MINUTES')
    }

    parameters {
        booleanParam(
            name: 'PUSH_TO_ZOT',
            defaultValue: false,
            description: '체크하면 빌드한 이미지 5개를 Zot에 업로드합니다.'
        )

        string(
            name: 'ZOT_HOST',
            defaultValue: '',
            description: '레지스트리 주소. https://와 경로 없이 입력합니다. 예: registry.example.com'
        )

        booleanParam(
            name: 'UPDATE_WEB_GITOPS',
            defaultValue: false,
            description: 'Zot 업로드 후 웹 이미지 digest를 CD 브랜치에 기록합니다.'
        )
    }

    environment {
        SOURCE_URL = 'https://service-1.example.invalid/gitea/ksdd2-mlops.git'
        SOURCE_BRANCH = 'refactor/podman-entrypoint'
        ZOT_PREFIX = 'ksdd2'
    }

    stages {
        stage('실행 환경 확인') {
            steps {
                sh '''
                    set -eu

                    id
                    command -v git
                    command -v buildah

                    buildah --version
                    buildah info >/dev/null

                    buildah unshare sh -c \\
                      'cat /proc/self/uid_map; cat /proc/self/gid_map'
                '''
                script {
                    if (params.PUSH_TO_ZOT) {
                        def host = params.ZOT_HOST.trim()
                        if (!host || host.contains('/') ||
                            host.find(/\s/) || host.contains('@')) {
                            error 'ZOT_HOST에 프로토콜·경로·인증정보 없이 호스트명과 선택적 포트만 입력하세요.'
                        }

                        env.REGISTRY_HOST = host
                    }
                }
            }
        }

        stage('소스 체크아웃') {
            steps {
                dir('source') {
                    deleteDir()

                    git(
                        url: env.SOURCE_URL,
                        branch: env.SOURCE_BRANCH,
                        credentialsId: 'gitea-gitops'
                    )

                    script {
                        env.IMAGE_TAG = sh(
                            returnStdout: true,
                            script: '''
                                set -eu

                                commit=$(git rev-parse --short=12 HEAD)
                                job=$(printf '%s' "$JOB_NAME" |
                                  git hash-object --stdin |
                                  cut -c1-12)
                                timestamp=$(date -u +%Y%m%dT%H%M%SZ)

                                printf '%s-%s-%s-%s\\n' \\
                                  "$commit" "$job" "$BUILD_NUMBER" "$timestamp"
                            '''
                        ).trim()

                        echo "소스 브랜치: ${env.SOURCE_BRANCH}"
                        echo "이미지 태그: ${env.IMAGE_TAG}"
                    }
                }
            }
        }

        stage('빌드 입력 확인') {
            steps {
                dir('source') {
                    sh '''
                        set -eu

                        for name in api web mlflow prometheus grafana; do
                            test -f "containers/$name/Containerfile"
                        done

                        for file in requirements.txt main.py model_service.py db.py auth.py automation.py; do
                            test -f "serving/api/$file"
                        done

                        test -f infra/mlops/mlflow/requirements.txt
                        test -f infra/mlops/mlflow/start_mlflow.py
                        test -d serving/web
                        test -f containers/web/default.conf.template

                        printf '빌드 입력 확인 완료\\n'
                    '''
                }
            }
        }

        stage('서비스 이미지 빌드') {
            steps {
                dir('source') {
                    script {
                        def images = [
                            [name: 'api',        context: 'serving/api'],
                            [name: 'web',        context: '.'],
                            [name: 'mlflow',     context: 'infra/mlops/mlflow'],
                            [name: 'prometheus', context: '.'],
                            [name: 'grafana',    context: '.']
                        ]

                        images.each { image ->
                            withEnv([
                                "IMAGE_NAME=${image.name}",
                                "BUILD_CONTEXT=${image.context}"
                            ]) {
                                sh '''
                                    set -eu

                                    repository_root=$(pwd)
                                    containerfile="$repository_root/containers/$IMAGE_NAME/Containerfile"
                                    image="localhost/ksdd2/$IMAGE_NAME:$IMAGE_TAG"

                                    printf '빌드 대상: %s\\n' "$IMAGE_NAME"
                                    printf '빌드 컨텍스트: %s\\n' "$BUILD_CONTEXT"

                                    # 캐시를 체크아웃 디렉터리 밖에 두어 빌드 컨텍스트에 포함되지 않게 합니다.
                                    export XDG_CACHE_HOME="$WORKSPACE/.buildah-cache"
                                    mkdir -p -- "$XDG_CACHE_HOME"
                                    if [ ! -w "$XDG_CACHE_HOME" ] || [ ! -x "$XDG_CACHE_HOME" ]; then
                                        printf 'Buildah 캐시 쓰기 또는 탐색 불가: %s\\n' "$XDG_CACHE_HOME" >&2
                                        exit 1
                                    fi
                                    printf 'Buildah 캐시 경로: %s\\n' "$XDG_CACHE_HOME"

                                    buildah build \\
                                      --layers \\
                                      --format oci \\
                                      --file "$containerfile" \\
                                      --tag "$image" \\
                                      "$BUILD_CONTEXT"

                                    buildah inspect --type image "$image" >/dev/null
                                '''
                            }
                        }
                    }
                }
            }
        }

        stage('빌드 결과 기록') {
            steps {
                dir('ci-output') {
                    deleteDir()
                    sh '''
                        set -eu
                        : > built-images.txt

                        for name in api web mlflow prometheus grafana; do
                            image="localhost/ksdd2/$name:$IMAGE_TAG"
                            buildah inspect --type image "$image" >/dev/null

                            printf '%s\\n' "$image" >> built-images.txt
                        done
                        cat built-images.txt
                    '''
                }

                archiveArtifacts artifacts: 'ci-output/built-images.txt'
            }
        }

        stage('Trivy 취약점 검사') {
            steps {
                dir('ci-output/trivy') {
                    deleteDir()
                    sh '''
                        set -eu
                        trivy --version

                        for name in api web mlflow prometheus grafana; do
                            (
                                image="localhost/ksdd2/$name:$IMAGE_TAG"
                                scan_dir=$(mktemp -d)
                                trap 'rm -rf -- "$scan_dir"' EXIT

                                echo "Scanning: $image"

                                buildah push "$image" "oci:$scan_dir/image:$IMAGE_TAG"
                                trivy image \\
                                  --input "$scan_dir/image" \\
                                  --scanners vuln \\
                                  --exit-code 0 \\
                                  --format json \\
                                  --output "$name.json.tmp"

                                test -s "$name.json.tmp"
                                mv "$name.json.tmp" "$name.json"
                            )
                        done
                    '''
                }
            }

            post {
                always {
                    archiveArtifacts artifacts: 'ci-output/trivy/*.json',
                                     allowEmptyArchive: true
                }
            }
        }

        stage('Zot 업로드') {
            when {
                expression { params.PUSH_TO_ZOT }
            }

            steps {
                withCredentials([
                    usernamePassword(
                        credentialsId: 'zot-push',
                        usernameVariable: 'ZOT_USER',
                        passwordVariable: 'ZOT_PASSWORD'
                    )
                ]) {
                    dir('ci-output') {
                        sh '''
                            set +x
                            set -eu
                            umask 077

                            auth_dir=$(mktemp -d)
                            trap 'rm -rf -- "$auth_dir"' EXIT
                            auth_file="$auth_dir/auth.json"

                            printf '%s\\n' "$ZOT_PASSWORD" |
                              buildah login \\
                                --authfile "$auth_file" \\
                                --tls-verify=true \\
                                --username "$ZOT_USER" \\
                                --password-stdin \\
                                "$REGISTRY_HOST"

                            unset ZOT_USER ZOT_PASSWORD

                            : > published-images.txt

                            for name in api web mlflow prometheus grafana; do
                                local_image="localhost/ksdd2/$name:$IMAGE_TAG"
                                repository="$REGISTRY_HOST/$ZOT_PREFIX/$name"

                                buildah push \\
                                  --authfile "$auth_file" \\
                                  --tls-verify=true \\
                                  --digestfile "$auth_dir/digest" \\
                                  "$local_image" \\
                                  "docker://$repository:$IMAGE_TAG"

                                digest=$(cat "$auth_dir/digest")
                                printf '%s %s:%s %s@%s\\n' \\
                                  "$name" "$repository" "$IMAGE_TAG" \\
                                  "$repository" "$digest" \\
                                  >> published-images.txt
                            done

                            cat published-images.txt
                        '''
                    }
                }
                archiveArtifacts artifacts: 'ci-output/published-images.txt'
            }
        }
        stage('웹 배포 이미지 Git에 기록') {
            when {
                expression { params.PUSH_TO_ZOT && params.UPDATE_WEB_GITOPS }
            }

            steps {
                dir('web-gitops') {
                    deleteDir()
                    git(
                        url: env.SOURCE_URL,
                        branch: 'cd/zerodefect-api',
                        credentialsId: 'gitea-scm',
                        poll: false,
                        changelog: false
                    )

                    withCredentials([
                        usernamePassword(
                            credentialsId: 'gitea-gitops',
                            usernameVariable: 'GIT_PUSH_USER',
                            passwordVariable: 'GIT_PUSH_PASSWORD'
                        )
                    ]) {
                        sh '''
                            set +x
                            set -eu

                            values_file=deploy/kind/charts/zerodefect-web/values.yaml
                            published_file="$WORKSPACE/ci-output/published-images.txt"

                            web_image=$(awk '
                                $1 == "web" {
                                    if (NF != 3) bad = 1
                                    count++
                                    image = $3
                                }
                                END {
                                    if (bad || count != 1) exit 1
                                    print image
                                }
                            ' "$published_file")

                            if ! printf '%s' "$web_image" |
                                grep -Eq '^zerodefect-zot[.]lab[.]terminal-lab[.]kr/ksdd2/web@sha256:[0-9a-f]{64}$'; then
                                echo "예상한 Zot 웹 이미지 digest 형식이 아닙니다."
                                exit 1
                            fi

                            umask 077
                            temp_dir=$(mktemp -d)
                            trap 'rm -rf -- "$temp_dir"' EXIT

                            awk -v image="$web_image" '
                                /^image:/ {
                                    count++
                                    print "image: \\"" image "\\""
                                    next
                                }
                                { print }
                                END { if (count != 1) exit 1 }
                            ' "$values_file" > "$temp_dir/values.yaml"
                            cat "$temp_dir/values.yaml" > "$values_file"

                            if git diff --quiet -- "$values_file"; then
                                echo "웹 이미지가 이미 Git에 기록돼 있습니다."
                                exit 0
                            fi

                            cat > "$temp_dir/askpass" <<'EOF'
#!/bin/sh
case "$1" in
    *Username*) printf '%s\\n' "$GIT_PUSH_USER" ;;
    *Password*) printf '%s\\n' "$GIT_PUSH_PASSWORD" ;;
    *) exit 1 ;;
esac
EOF
                            chmod 700 "$temp_dir/askpass"

                            git diff --check -- "$values_file"
                            git add -- "$values_file"
                            git -c user.name='ZeroDefect Jenkins' \
                                -c user.email='jenkins@zerodefect.invalid' \
                                commit -m "chore(deploy): update web image to $IMAGE_TAG" \
                                -- "$values_file"

                            LC_ALL=C GIT_TERMINAL_PROMPT=0 GIT_ASKPASS="$temp_dir/askpass" \
                                git push origin HEAD:refs/heads/cd/zerodefect-api
                        '''
                    }
                }
            }
        }
    }
}
