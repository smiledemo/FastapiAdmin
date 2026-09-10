# -*- coding: utf-8 -*-

from fastapi import APIRouter, Depends, Path
from fastapi.responses import JSONResponse

from app.common.response import SuccessResponse
from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.core.logger import logger

KnowledgeShareRouter = APIRouter(prefix="/knowledge_file", tags=["知识库文件"])
