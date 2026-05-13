import sys
import subprocess

try:
    import docx
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--user", "python-docx"])
    import docx

try:
    from pypdf import PdfReader
except ImportError:
    try:
        from PyPDF2 import PdfReader
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--user", "pypdf"])
        from pypdf import PdfReader

def read_docx(file_path):
    doc = docx.Document(file_path)
    return "\n".join([para.text for para in doc.paragraphs])

def read_pdf(file_path):
    reader = PdfReader(file_path)
    text = ""
    for page in reader.pages:
        text += page.extract_text() + "\n"
    return text

print("--- DOCX CONTENT ---")
try:
    print(read_docx("🎯 EVENT MANAGEMENT SYSTEM.docx"))
except Exception as e:
    print("Error reading docx:", e)

print("--- PDF CONTENT ---")
try:
    print(read_pdf("Presentation - Smart Event Management System (3).pdf"))
except Exception as e:
    print("Error reading pdf:", e)
