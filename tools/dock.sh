#!/usr/bin/env bash
# 進入 udxs/ispd27:v2 容器（互動 shell），repo 掛在相同路徑。
# 進去後先執行：unset OPENROAD_EXE

docker run -it --rm --user 1000:1000 \
    -v /home/haoyu/ISPD2027/ISPD27-Contest:/home/haoyu/ISPD2027/ISPD27-Contest \
    -w /home/haoyu/ISPD2027/ISPD27-Contest \
    udxs/ispd27:v2
