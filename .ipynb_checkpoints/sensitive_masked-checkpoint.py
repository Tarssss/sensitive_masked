# coding=utf-8

import os
import time
import logging
from docx import Document
from docx.shared import RGBColor
from docx.enum.text import WD_COLOR_INDEX
import platform
import re
import torch
from transformers import AutoTokenizer, AutoModelForTokenClassification, pipeline

# 创建logs目录
if not os.path.exists('logs'):
    os.makedirs('logs')

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(
            f'logs/data_mask_{time.strftime("%Y%m%d_%H%M%S")}.log',
            encoding='utf-8'
        )
    ]
)
logger = logging.getLogger(__name__)

class DataAnonymizer:
    def __init__(self, excluded_entities=None):
        self.total_entity_counts = {'人名': 0, '机构': 0, '岗位': 0, '电话': 0, '身份证': 0, '地址': 0, '编号ID': 0}
        self.processed_segments = 0
        self.total_sensitive_count = 0
        self.identified_entities = {'人名': set(), '机构': set(), '岗位': set(), '电话': set(), '身份证': set(), '地址': set(), '编号ID': set()}
        
        self.excluded_entities = set(excluded_entities) if excluded_entities else set()
        
        logger.info("正在加载模型...")
        logger.info(f"系统信息: {platform.system()} {platform.machine()}")
        self._load_model()
        self._load_regex_patterns()
        self._load_hanlp_address_parser()

    def _load_model(self):
        """加载HF NER模型（自动选GPU）"""
        try:
            logger.info("加载NER模型（HF Transformers格式）...")
            hf_model_path = "./models"
            if not os.path.exists(hf_model_path):
                raise FileNotFoundError(f"本地模型路径不存在: {hf_model_path}")
            
            tokenizer = AutoTokenizer.from_pretrained(hf_model_path)
            model = AutoModelForTokenClassification.from_pretrained(hf_model_path)

            device = 0 if torch.cuda.is_available() else -1
            if device >= 0:
                logger.info("检测到 GPU，可用 -> 将 NER pipeline 放到 GPU")
            else:
                logger.info("未检测到 GPU 或未启用 -> 使用 CPU 运行 NER pipeline")

            self.ner_pipeline = pipeline(
                "token-classification",
                model=model,
                tokenizer=tokenizer,
                aggregation_strategy="simple",
                device=device
            )
            logger.info("NER模型加载完成")
            
        except Exception as e:
            logger.error(f"模型加载失败: {str(e)}")
            raise

    def _load_regex_patterns(self):
        """加载正则表达式模式，包括地址作为回退方案"""
        self.patterns = {
            '电话': re.compile(r'(?:(?:1[3-9]\d{9})|(?:86-1[3-9]\d{9})|(?:\d{3,4}-\d{7,8}))'),
            '身份证': re.compile(r'(\d{17}[0-9xX]|\d{15})'),
            '编号ID': re.compile(r'(?:[a-zA-Z\d]{5,20})'),
            '地址': re.compile(r'[\u4e00-\u9fa5]{2,}(?:省|市|区|县|镇|乡|村|路|街|道|巷|胡同|小区|园区|大厦|楼|号)[\u4e00-\u9fa5\d-]*'),

        }

    def _load_hanlp_address_parser(self):
        """从本地加载HanLP地址解析器"""
        self.hanlp_ner_pipeline = None
        try:
            # 根据你提供的日志，这是正确的本地路径
            hanlp_local_model_path = "./hanlp/models/snapshots/12d07ae56c3196bdd3e5965c31b3c9a741f5f3a8"
            
            # 检查本地目录是否存在
            if not os.path.exists(hanlp_local_model_path):
                logger.error(f"HanLP模型本地目录 {hanlp_local_model_path} 不存在。")
                raise FileNotFoundError("HanLP模型本地路径不存在。")

            logger.info(f"尝试从本地路径加载HanLP模型：{hanlp_local_model_path}")
            
            tokenizer = AutoTokenizer.from_pretrained(hanlp_local_model_path)
            model = AutoModelForTokenClassification.from_pretrained(hanlp_local_model_path)

            device = 0 if torch.cuda.is_available() else -1
            self.hanlp_ner_pipeline = pipeline(
                "token-classification",
                model=model,
                tokenizer=tokenizer,
                aggregation_strategy="simple",
                device=device
            )

            if '地址' in self.patterns:
                del self.patterns['地址']
            
            logger.info("HanLP模型本地加载成功，将使用其进行地址识别。")
        except Exception as e:
            logger.warning(f"HanLP模型本地加载失败: {str(e)}")
            logger.warning("将回退到使用正则表达式进行地址识别。")
            self.hanlp_ner_pipeline = None

    def process_text_and_get_replacements(self, text: str):
        """
        使用NER、正则表达式和HanLP地址解析进行识别，并生成脱敏后的替换词
        """
        if not isinstance(text, str) or not text.strip():
            return []
        
        replacements = {}
        
        try:
            # 1. 优先使用正则表达式进行识别（精确匹配，包括电话、身份证、编号ID、公司/银行）
            for entity_type, pattern in self.patterns.items():
                for match in pattern.finditer(text):
                    original_word = match.group(0)
                    if original_word not in replacements and original_word not in self.excluded_entities:
                        masked_str = original_word[0] + '*' * (len(original_word) - 2) + original_word[-1] if len(original_word) >= 2 else '*' * len(original_word)
                        replacements[original_word] = {
                            'tag': entity_type,
                            'word': original_word,
                            'replacement': masked_str,
                            'counter_key': entity_type,
                            'original_match': original_word
                        }

            # 2. 使用 HanLP 模型进行地址识别
            if self.hanlp_ner_pipeline:
                entities_raw_hanlp = self.hanlp_ner_pipeline(text)
                for e in entities_raw_hanlp:
                    word = e.get('word', '')
                    tag = e.get('entity_group', '')
                    if tag == 'LOC' and word not in replacements and word not in self.excluded_entities:
                        masked_str = word[0] + '*' * (len(word) - 2) + word[-1] if len(word) >= 2 else '*' * len(word)
                        replacements[word] = {
                            'tag': '地址',
                            'word': word,
                            'replacement': masked_str,
                            'counter_key': '地址',
                            'original_match': word
                        }
            
            # 3. 使用你的HF NER模型进行识别（人名、岗位），并过滤机构实体
            entities_raw = self.ner_pipeline(text)
            entity_type_map = {'PER': '人名', 'ORG': '机构', 'LOC': '机构', 'NR': '人名', 'NT': '机构', 'NN': '岗位'}
            
            for e in entities_raw:
                word = e.get('word', '')
                tag = e.get('entity_group', '')

                if not word or tag not in entity_type_map:
                    continue
                
                clean_word = re.sub(r'\s+', '', word)
                if not clean_word or clean_word in replacements or clean_word in self.excluded_entities:
                    continue
                
                # 仅处理人名和岗位
                if tag in ['PER', 'NR', 'NN']:
                    masked_str = clean_word[0] + '*' * (len(clean_word) - 2) + clean_word[-1] if len(clean_word) >= 2 else '*' * len(clean_word)
                    replacements[clean_word] = {
                        'tag': tag,
                        'word': clean_word,
                        'replacement': masked_str,
                        'counter_key': entity_type_map[tag],
                        'original_match': word
                    }
                # 如果是机构，仅在包含特定后缀时才识别
                elif tag in ['ORG', 'LOC', 'NT'] and ('公司' in clean_word or '银行' in clean_word):
                    masked_str = clean_word[0] + '*' * (len(clean_word) - 2) + clean_word[-1] if len(clean_word) >= 2 else '*' * len(clean_word)
                    replacements[clean_word] = {
                        'tag': tag,
                        'word': clean_word,
                        'replacement': masked_str,
                        'counter_key': entity_type_map[tag],
                        'original_match': word
                    }

        except Exception as e:
            logger.warning(f"处理文本失败: {str(e)}")
            return []
            
        return sorted(replacements.values(), key=lambda x: len(x['word']), reverse=True)

def _process_paragraph(paragraph, anonymizer):
    """处理一个段落，将敏感信息替换为脱敏字符串并高亮"""
    replacements = anonymizer.process_text_and_get_replacements(paragraph.text)
    
    if not replacements:
        return
        
    # 将段落内容分解为 [ (文本, is_highlighted), ... ] 列表
    spans = [(paragraph.text, False, None)]
    
    for rep in replacements:
        target_word = rep['word']
        replacement_str = rep['replacement']
        new_spans = []
        
        for text, is_highlighted, rep_info in spans:
            if is_highlighted:
                new_spans.append((text, is_highlighted, rep_info))
                continue
            
            matches = list(re.finditer(re.escape(target_word), text))
            
            if not matches:
                new_spans.append((text, is_highlighted, rep_info))
                continue
            
            last_end = 0
            for match in matches:
                start, end = match.span()
                
                if start > last_end:
                    new_spans.append((text[last_end:start], False, None))
                
                # 这里使用脱敏后的字符串
                new_spans.append((replacement_str, True, rep))
                
                last_end = end
                
            if last_end < len(text):
                new_spans.append((text[last_end:], False, None))
            
        spans = new_spans
    
    # 清空旧段落
    paragraph.text = ""
    # 根据span列表重新构建段落
    for text, is_highlighted, rep_info in spans:
        if not text:
            continue
        run = paragraph.add_run(text)
        if is_highlighted:
            run.font.highlight_color = WD_COLOR_INDEX.YELLOW
            # 记录统计信息
            if rep_info:
                anonymizer.total_sensitive_count += 1
                anonymizer.total_entity_counts[rep_info['counter_key']] += 1
                anonymizer.identified_entities[rep_info['counter_key']].add(rep_info['word'])
            
def process_docx_and_save_new(input_docx: str, output_docx: str, excluded_entities: list = None) -> bool:
    """读取docx文件，处理后保持格式并保存为新的docx文件"""
    try:
        start_time = time.time()
        logger.info(f"正在处理文件: {input_docx}")
        
        if not os.path.exists(input_docx):
            logger.error(f"输入文件不存在: {input_docx}")
            return False
        
        doc = Document(input_docx)
        anonymizer = DataAnonymizer(excluded_entities=excluded_entities)
        
        total_items = len(doc.paragraphs) + sum(len(table.rows) * len(table.columns) for table in doc.tables)
        processed_count = 0

        # --- 处理段落 ---
        for para in doc.paragraphs:
            if not para.text.strip():
                processed_count += 1
                continue
            
            _process_paragraph(para, anonymizer)
            
            processed_count += 1
            if processed_count % 10 == 0 or processed_count == total_items:
                logger.info(f"处理进度: {processed_count}/{total_items} 项")

        # --- 处理表格 ---
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    for para in cell.paragraphs:
                        if not para.text.strip():
                            continue

                        _process_paragraph(para, anonymizer)
                        
        # 统计信息
        end_time = time.time()
        process_time = end_time - start_time
        minutes = int(process_time // 60)
        seconds = int(process_time % 60)
        
        doc.save(output_docx)
        
        print("\n" + "="*50)
        print("处理完成统计")
        print("="*50)
        print(f"总处理项数：{processed_count}项")
        print(f"\n敏感信息识别统计：")
        print(f"- 总计识别敏感信息：{anonymizer.total_sensitive_count}处")
        for key in ['人名', '机构', '岗位', '电话', '身份证', '地址', '编号ID']:
            print(f"  * {key}：{anonymizer.total_entity_counts.get(key, 0)}处")
        
        print("\n识别到的实体详情：")
        print("-" * 50)
        for key in ['人名', '机构', '岗位', '电话', '身份证', '地址', '编号ID']:
            if anonymizer.identified_entities[key]:
                print(f"\n识别到的{key}：")
                for item in sorted(anonymizer.identified_entities[key]):
                    print(f"  - {item}")
        
        print("\n" + "-" * 50)
        print(f"\n处理用时：{minutes}分{seconds}秒")
        print(f"处理结果已保存到：{output_docx}")
        print("="*50)
        
        return True
        
    except Exception as e:
        logger.error(f"文件处理失败: {str(e)}")
        return False

if __name__ == "__main__":
    try:
        input_file = "./data/审计报告脱敏测试.docx"
        output_file = "./data/审计报告脱敏测试_masked.docx"
        
        os.makedirs(os.path.dirname(output_file), exist_ok=True)
        
        # 将 "人民银行" 和其他不想识别的机构添加到排除列表中
        exclude_institutions = ["人民银行", "国家金融监督管理总局", "国家金融管理局","国家外汇管理局", "国家税务总局", "中国证券监督管理委员会"]
        
        print(f"\n系统信息: {platform.system()} {platform.machine()}")
        print(f"Python版本: {platform.python_version()}")
        print("\n开始处理文件...")
        
        success = process_docx_and_save_new(
            input_docx=input_file,
            output_docx=output_file,
            excluded_entities=exclude_institutions
        )
        
        if not success:
            print("\n=== 处理失败 ===")
            print("请检查日志获取详细错误信息")
            
    except Exception as e:
        logger.error(f"程序执行出错: {str(e)}")
        print(f"\n错误：程序执行过程中出现问题：{str(e)}")