#!/usr/bin/env bash
# 三队共享（v1）：拉别人的 → 发布自己的 → 追问（v1.4）→ 上传，一次跑完。LEISPEC 每 3 分钟跑一次（systemd 定时器样例在 ../systemd/）。
# 只用 aws CLI 和 python3（标准库）。凭证用 EC2 实例角色（默认凭证链），不要把密钥写进这里。
#
#   TEAM=<队名> bash share_sync.sh          # HUB 默认 agw-peer-share-yrfklq（三队共用的 hub 桶）
#   可选：OUT（要发布的目录，默认 ~/agw-share/out/v1）
#         IN（收件目录，默认 ~/agw-share/in）
#         PEER（合并结果，默认 ~/agw-share/peer_notes.json；清洗后的按种类 jsonl 在它旁边的 clean/）
#         PUBLISH_CMD（发布前先跑的命令，例如自己的导出脚本；不设就直接发布 OUT 里现有的）
#         PUBLISH_EVERY_S（v1.4：PUBLISH_CMD 隔多少秒才重跑一次，默认 0 = 每轮都跑；3 分钟一轮时建议 3600，别队就不会每 3 分钟重下一遍）
#         QA=1（v1.4：跑 qa.py：收答案、答别队问我们的、写 qa_ask / qa_ans）；QA_HOOK（答题的统计命令，不设就答 unsupported）
#         EXT_AUTO=1（v1.4：OUT 里 schema.py 没有的 <种类>.jsonl 也发，按值推类型；行里多写的字段不用开这个也会发出去）
#         QA_AUTO=1（自动问：我们没交成、别队交成过的任务）；QA_STATE、QA_ANSWERS（见 qa.py）
#         PULL_ONLY=1（只拉不发）；DRY_RUN=1（照常拉、生成、校验，但不上传）
#         DENY_FILE（自己的「不许发出去」清单，一行一个正则；默认用脚本旁边的 deny_outbound.re，没有就不查）
#         MSG=1（v1.5：跑 msg.py：收别队发给我们的消息、发我们发件箱里的；默认不跑）；MSG_OUTBOX（换发件箱，msg.py 自己读）；
#         MSG_TIMEOUT_S（msg.py 每一步最多跑几秒，默认 60；有 timeout 命令才管用）
#         DIGEST=0（v1.4.1：不写收件摘要；默认脚本旁边有 digest.py 就每轮写 PEER 旁边的 peer_inbox.md）
# v1.4 起先拉再发：追问要先看到别队这一轮的问题，才能在同一轮答。
set -euo pipefail
: "${TEAM:?要设 TEAM，例如 TEAM=MWANGYSPEC}"
HUB="${HUB:-agw-peer-share-yrfklq}"
D="$(cd "$(dirname "$0")" && pwd)"
OUT="${OUT:-$HOME/agw-share/out/v1}"
IN="${IN:-$HOME/agw-share/in}"
PEER="${PEER:-$HOME/agw-share/peer_notes.json}"
CLEAN="$(dirname "$PEER")/clean"
REGION="${AWS_REGION:-ap-northeast-1}"
DENY="${DENY_FILE:-$D/deny_outbound.re}"
mkdir -p "$OUT" "$IN" "$(dirname "$PEER")"
export OUT   # v1.4.1：答题 hook（qa_hook_basic.py）和 digest.py 读它
EA=""; [ "${EXT_AUTO:-0}" = "1" ] && EA="--ext-auto"   # v1.4：EXT_AUTO=1 → 你们自己加的新种类（schema.py 里没有的 <种类>.jsonl）也发
msgpy() {   # v1.5：msg.py 卡住（例：锁、磁盘）最多挡 MSG_TIMEOUT_S 秒，这一轮别的照常
  if command -v timeout >/dev/null 2>&1; then timeout "${MSG_TIMEOUT_S:-60}" python3 -I "$D/msg.py" "$@"; else python3 -I "$D/msg.py" "$@"; fi
}
digest() {  # v1.4.1：收件摘要 → PEER 旁边的 peer_inbox.md。坏了只记一行，这一轮别的照常
  if [ "${DIGEST:-1}" = "1" ] && [ -f "$D/digest.py" ]; then
    python3 -I "$D/digest.py" --team "$TEAM" --home "$(dirname "$PEER")" --out "$OUT" --clean "$CLEAN" || echo "digest failed (exit $?), continuing" >&2
  fi
}

# 拉另外两队的（自己的不拉），校验、清洗后合成一份 peer_notes.json，并按种类写 clean/<种类>.jsonl（给 peer_sql.py、qa.py 用）
# --exact-timestamps（11-30 补）：不加的话，大小没变的文件不会重新下载。别队新的 manifest 和旧的一样大，本地就留着旧 manifest，
# 新数据文件对不上 sha256，整个文件被拒。
aws s3 sync "s3://$HUB/share/" "$IN/" --region "$REGION" --exclude "$TEAM/*" --delete --exact-timestamps --only-show-errors
python3 -I "$D/kit.py" ingest "$IN" --self "$TEAM" --out "$PEER"
# v1.5：MSG=1 → 收消息（msg.py inbox）：clean/msg.jsonl 里发给我们的 → msg_inbox.{jsonl,md}（PEER 旁边）。收是拉的一部分，PULL_ONLY=1 也跑。
if [ "${MSG:-0}" = "1" ]; then
  msgpy inbox --team "$TEAM" --clean "$CLEAN" --home "$(dirname "$PEER")" || echo "msg inbox failed (exit $?), continuing" >&2
fi

[ "${PULL_ONLY:-0}" = "1" ] && { digest; exit 0; }

# v1.5：MSG=1 → 发消息（msg.py export）：发件箱 → OUT/msg.jsonl。
# 放在 PUBLISH_CMD 前面：导出脚本要是自己也用 kit.write_manifest 查 OUT 里的每个 <种类>.jsonl，上一轮留下的 msg.jsonl 要是不过了
# （例：deny 清单加了词），导出就退出码 1，这一轮停在那里，下一轮还是它。msg.py 出错只记一行：这一轮不发 msg.jsonl，别的照常发。
if [ "${MSG:-0}" = "1" ]; then
  msgpy export --out "$OUT" --team "$TEAM" --deny "$DENY" \
    || { echo "msg export failed (exit $?): msg.jsonl not published this round" >&2; rm -f "$OUT/msg.jsonl"; }
fi

if [ -n "${PUBLISH_CMD:-}" ]; then
  STAMP="$(dirname "$OUT")/.publish_stamp_$TEAM"          # 不放在 OUT 里，免得被传上去
  AGE=$(( $(date +%s) - $(stat -c %Y "$STAMP" 2>/dev/null || stat -f %m "$STAMP" 2>/dev/null || echo 0) ))
  if [ "${PUBLISH_EVERY_S:-0}" -le 0 ] || [ "$AGE" -ge "${PUBLISH_EVERY_S:-0}" ] || [ ! -f "$OUT/manifest.json" ]; then
    bash -c "$PUBLISH_CMD"
    touch "$STAMP"
  fi
fi

if [ "${QA:-0}" = "1" ]; then
  QARGS=(run --team "$TEAM" --out "$OUT" --clean "$CLEAN")
  [ -n "${QA_HOOK:-}" ] && QARGS+=(--hook "$QA_HOOK")
  [ "${QA_AUTO:-0}" = "1" ] && QARGS+=(--auto)
  [ -f "$DENY" ] && QARGS+=(--deny "$DENY")
  python3 -I "$D/qa.py" "${QARGS[@]}"
fi
digest   # v1.4.1：追问答完、上传之前（摘要里有这一轮的答案）

# 不合格（坏行、像密钥的串、太大）就停，不上传
if [ -f "$DENY" ]; then
  python3 -I "$D/kit.py" manifest "$OUT" --team "$TEAM" --deny "$DENY" $EA
else
  python3 -I "$D/kit.py" manifest "$OUT" --team "$TEAM" $EA
fi
[ "${DRY_RUN:-0}" = "1" ] && { echo "DRY_RUN: not uploading $OUT"; exit 0; }
# 先传数据文件，最后传 manifest：别人拉到一半时最多是 sha256 对不上、这一轮丢掉那个文件，下一轮就好
aws s3 sync "$OUT/" "s3://$HUB/share/$TEAM/v1/" --region "$REGION" --exclude "manifest.json*" --exclude "*.tmp" --delete --only-show-errors
aws s3 cp "$OUT/manifest.json" "s3://$HUB/share/$TEAM/v1/manifest.json" --region "$REGION" --only-show-errors
