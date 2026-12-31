SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

.PHONY: help env up ps logs admin demo down install dev dev-docker test config

help:
	@printf '%s\n' \
		'Frontier-Signal-Radar 常用命令：' \
		'  make up                    首次自动生成 infra/.env，构建并启动完整 Compose 栈' \
		'  make admin [EMAIL=...]     创建首个管理员（交互输入密码）' \
		'  make demo                  写入虚构演示数据（仅本地/演示环境）' \
		'  make ps / logs / down      查看状态 / 跟随日志 / 停止（保留数据卷）' \
		'  make env                   只创建并校验 infra/.env' \
		'  make install               安装本地开发依赖（.venv + npm ci）' \
		'  make dev                   本地启动 API (:8000) 与 Web (:3000)，先停止 FSR Docker 栈' \
		'  make dev-docker            Docker 开发模式（API/Web 热更新），入口 http://localhost:8080' \
		'  make test                  运行完整验证（pytest、typecheck、build、语法、Compose）' \
		'  make config                用环境模板校验 Compose 配置'

env:
	@bash scripts/stack.sh env
up:
	@bash scripts/stack.sh up
ps:
	@bash scripts/stack.sh ps
logs:
	@bash scripts/stack.sh logs $(SERVICES)
admin:
	@bash scripts/stack.sh admin $(EMAIL)
demo:
	@bash scripts/stack.sh demo
down:
	@bash scripts/stack.sh down
config:
	@bash scripts/stack.sh config

install:
	python3 -m venv .venv
	.venv/bin/pip install -r apps/api/requirements.txt
	npm ci --prefix apps/web

dev:
	@bash scripts/dev-up.sh

dev-docker:
	@bash scripts/stack.sh dev-up

test:
	@bash scripts/verify.sh
