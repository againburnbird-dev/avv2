import sys

try:
    import fitz  # PyMuPDF
    
    doc = fitz.open("Документ Microsoft Word (4).pdf")
    full_text = []
    
    for i, page in enumerate(doc):
        text = page.get_text()
        full_text.append(f"\n{'='*60}\nPAGE {i+1}\n{'='*60}\n")
        full_text.append(text)
    
    print("\n".join(full_text))
    doc.close()
    
except ImportError:
    try:
        import PyPDF2
        
        with open("Документ Microsoft Word (4).pdf", "rb") as f:
            reader = PyPDF2.PdfReader(f)
            full_text = []
            
            for i, page in enumerate(reader.pages):
                text = page.extract_text()
                full_text.append(f"\n{'='*60}\nPAGE {i+1}\n{'='*60}\n")
                full_text.append(text)
            
            print("\n".join(full_text))
    
    except ImportError:
        print("Error: Neither fitz nor PyPDF2 is installed")
        print("Install with: pip install PyMuPDF" or "pip install PyPDF2")
        sys.exit(1)
except Exception as e:
    print(f"Error reading PDF: {e}")
    sys.exit(1)
