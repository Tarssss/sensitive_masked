import os
import time
import logging
import shutil
import tempfile
from fastapi import FastAPI, HTTPException, UploadFile, File, BackgroundTasks
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
# 导入你的核心代码文件
from anonymizer import DataAnonymizer, process_docx_and_save_new

# 日志配置（与你的核心文件保持一致）
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(
            f'logs/api_{time.strftime("%Y%m%d_%H%M%S")}.log',
            encoding='utf-8'
        )
    ]
)
logger = logging.getLogger(__name__)

# 创建日志目录
if not os.path.exists('logs'):
    os.makedirs('logs')

# 实例化 FastAPI 应用
app = FastAPI(
    title="敏感信息脱敏服务",
    description="一个基于BERT和HanLP的敏感信息脱敏API"
)

# 挂载静态文件目录，用于提供HTML页面
app.mount("/static", StaticFiles(directory="static"), name="static")

# 在应用启动时加载模型
@app.on_event("startup")
async def load_models():
    """在应用启动时加载模型，确保只加载一次"""
    global anonymizer
    try:
        # 你的敏感信息排除列表
        exclude_institutions = ["人民银行", "国家金融监督管理总局", "国家金融管理局", "国家外汇管理局", "国家税务总局", "中国证券监督管理委员会"]
        anonymizer = DataAnonymizer(excluded_entities=exclude_institutions)
        logger.info("模型加载完成，服务准备就绪。")
    except Exception as e:
        logger.error(f"模型加载失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="模型加载失败，请检查日志。")

# 定义主页路由，直接返回 index.html
@app.get("/")
def read_root():
    return FileResponse("static/index.html")

# 定义文件上传和处理的路由
@app.post("/anonymize_docx/")
async def anonymize_docx_file(background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    """接收一个Word文件，对其进行脱敏处理，并返回处理后的文件。"""
    logger.info("接收到文件脱敏请求...")
    
    # 关键修改：手动创建临时目录，不使用with语句
    temp_dir = tempfile.mkdtemp()
    
    input_file_path = os.path.join(temp_dir, file.filename)
    output_file_path = os.path.join(temp_dir, f"anonymized_{file.filename}")
    
    try:
        # 保存上传文件到临时目录
        with open(input_file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
            
        # 调用核心处理函数
        success = process_docx_and_save_new(
            input_docx=input_file_path,
            output_docx=output_file_path,
            excluded_entities=anonymizer.excluded_entities
        )
        
        if not success:
            raise HTTPException(status_code=500, detail="文件处理失败，请检查日志。")

        # 检查文件是否确实存在
        if not os.path.exists(output_file_path):
            raise HTTPException(status_code=500, detail="处理后的文件未找到，请检查日志。")
            
        # 创建一个FileResponse
        response = FileResponse(
            path=output_file_path, 
            filename=f"anonymized_{file.filename}",
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        
        # 将清理任务添加到后台，确保响应发送后才执行
        background_tasks.add_task(shutil.rmtree, temp_dir)
        
        return response
        
    except Exception as e:
        # 捕获所有可能的异常，清理临时文件，然后重新抛出
        logger.error(f"文件处理过程中发生错误: {str(e)}", exc_info=True)
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"文件处理失败: {str(e)}")


if __name__ == "__main__":
    uvicorn.run("api:app", host="0.0.0.0", port=8000)