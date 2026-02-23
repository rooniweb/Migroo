import streamlit as st
import os
import dotenv
import uuid
import mimetypes
# check if it's linux so it works on Streamlit Cloud
if os.name == 'posix':
    __import__('pysqlite3')
    import sys
    sys.modules['sqlite3'] = sys.modules.pop('pysqlite3')

from langchain_openai import ChatOpenAI, AzureChatOpenAI
from langchain_anthropic import ChatAnthropic
from langchain.schema import HumanMessage, AIMessage

from rag_methods import (
    load_doc_to_db, 
    load_url_to_db,
    stream_llm_response,
    stream_llm_rag_response,
)

dotenv.load_dotenv()

if "AZ_OPENAI_API_KEY" not in os.environ:
    MODELS = [
        # "openai/o1-mini",
        "openai/gpt-4o",
        "openai/gpt-4o-mini",
        "anthropic/claude-3-5-sonnet-20240620",
    ]

    MODELS = ["openai/gpt-4o-mini"]
else:
    MODELS = ["azure-openai/gpt-4o"]


st.set_page_config(
    page_title="SMS - Migration Support Assistant", 
    page_icon="🧠",
    layout="centered", 
    initial_sidebar_state="expanded"
)


# --- Logo Migroo ---
col1, col2, col3 = st.columns([1, 2, 1])
with col2:
    st.image("images/migroo_logo-removebg-preview_2.png", width=300)
#st.image("images/migroo_logo-removebg-preview_2.png", width=300)



# --- Header ---
st.markdown("""
<h2 style='text-align: center; color: #2c3e50;'>
🔁🛠️ Migroo — Votre Assistant au support de Migration SMS
</h2>
<p style='text-align: center; color: #7f8c8d; font-size:16px;'>
Posez vos questions sur les procédures, étapes techniques ou validations liées au système SMS. Migroo vous guide dans chaque phase de la transformation.
</p>
""", unsafe_allow_html=True)

# --- Initial Setup ---
if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())

if "rag_sources" not in st.session_state:
    st.session_state.rag_sources = []

if "messages" not in st.session_state:
    st.session_state.messages = [
        {"role": "user", "content": "Salut"},
        {"role": "assistant", "content": "Salut ! Comment puis-je vous aider aujourd'hui ?"}
]


# --- Side Bar LLM API Tokens ---
with st.sidebar:
    default_key = "sk-testkey1234567890"  # Placeholder for development, should not be used in production
    if "AZ_OPENAI_API_KEY" not in os.environ:
        default_openai_api_key = os.getenv("OPENAI_API_KEY") if os.getenv("OPENAI_API_KEY") is not None else default_key  # only for development environment, otherwise it should return None
        with st.popover("🔐 OpenAI"):
            openai_api_key = st.text_input(
                "Insérer votre clé API OpenAI (https://platform.openai.com/)", 
                value=default_openai_api_key, 
                type="password",
                disabled=True,
                key="openai_api_key",
            )
        default_anthropic_api_key = os.getenv("ANTHROPIC_API_KEY") if os.getenv("ANTHROPIC_API_KEY") is not None else default_key
        with st.popover("🔐 Anthropic"):
            anthropic_api_key = st.text_input(
                "Insérez votre clé API Anthropic (https://console.anthropic.com/)", 
                value=default_anthropic_api_key, 
                type="password",
                key="anthropic_api_key",
            )
        anthropic_api_key = None
    else:
        openai_api_key,anthropic_api_key = None, None
        st.session_state.openai_api_key = None
        az_openai_api_key = os.getenv("AZ_OPENAI_API_KEY")
        st.session_state.az_openai_api_key = az_openai_api_key


# 📁 Répertoire contenant les fichiers
DOCUMENTS_DIR = "./docs"

# Classe factice pour simuler un UploadedFile de Streamlit
class FakeUploadedFile:
    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)
        self._content = open(path, "rb").read()
        self.type = mimetypes.guess_type(path)[0] or "application/octet-stream"

    def read(self):
        return self._content

# Lister les fichiers compatibles
docs_supportés = [f for f in os.listdir(DOCUMENTS_DIR) 
                  if f.lower().endswith((".pdf", ".txt", ".docx", ".md", ".eml"))]

# Convertir en "faux uploads"
fake_uploaded_files = [FakeUploadedFile(os.path.join(DOCUMENTS_DIR, f)) for f in docs_supportés]

# Injecter dans session_state comme si l'utilisateur les avait uploadés
st.session_state.rag_docs = fake_uploaded_files
if "rag_sources" not in st.session_state:
    st.session_state.rag_sources = []

# Appeler la fonction existante
load_doc_to_db()




# --- Main Content ---
# Checking if the user has introduced the OpenAI API Key, if not, a warning is displayed
missing_openai = openai_api_key == "" or openai_api_key is None or "sk-" not in openai_api_key
missing_anthropic = anthropic_api_key == "" or anthropic_api_key is None
if missing_openai and missing_anthropic and ("AZ_OPENAI_API_KEY" not in os.environ):
    st.write("#")
    st.warning("⬅️ Veuillez introduire une clé API pour continuer...")

else:
    # Sidebar
    with st.sidebar:
        st.divider()
        models = []
        for model in MODELS:
            if "openai" in model and not missing_openai:
                models.append(model)
            elif "anthropic" in model and not missing_anthropic:
                models.append(model)
            elif "azure-openai" in model:
                models.append(model)

        st.selectbox(
            "🤖 Select a Model", 
            options=models,
            key="model",
        )

        cols0 = st.columns(2)
        with cols0[0]:
            is_vector_db_loaded = ("vector_db" in st.session_state and st.session_state.vector_db is not None)
            st.toggle(
                "Utiliser le RAG", 
                value=is_vector_db_loaded, 
                key="use_rag", 
                disabled=not is_vector_db_loaded,
            )

        with cols0[1]:
            st.button("Effacer le chat", on_click=lambda: st.session_state.messages.clear(), type="primary")

        #st.header("RAG Sources:")
            
    
        # File upload input for RAG with documents
        st.file_uploader(
            "📄 Charger un document", 
            type=["pdf", "txt", "docx", "md", "eml"],
            accept_multiple_files=True,
            on_change=load_doc_to_db,
            key="rag_docs",
        )

        # URL input for RAG with websites
        st.text_input(
            "🌐 Introduire une URL", 
            placeholder="https://example.com",
            on_change=load_url_to_db,
            key="rag_url",
        )

        with st.expander(f"📚 Documents en Connaissances ({0 if not is_vector_db_loaded else len(st.session_state.rag_sources)})"):
            st.write([] if not is_vector_db_loaded else [source for source in st.session_state.rag_sources])

    
    # Main chat app
    model_provider = st.session_state.model.split("/")[0]
    ChatOpenAI.model_rebuild()
    if model_provider == "openai":
        llm_stream = ChatOpenAI(
            api_key=openai_api_key,
            model_name=st.session_state.model.split("/")[-1],
            temperature=0.3,
            streaming=True,
        )
    elif model_provider == "anthropic":
        llm_stream = ChatAnthropic(
            api_key=anthropic_api_key,
            model=st.session_state.model.split("/")[-1],
            temperature=0.3,
            streaming=True,
        )
    elif model_provider == "azure-openai":
        llm_stream = AzureChatOpenAI(
            azure_endpoint=os.getenv("AZ_OPENAI_ENDPOINT"),
            openai_api_version="2024-02-15-preview",
            model_name=st.session_state.model.split("/")[-1],
            openai_api_key=os.getenv("AZ_OPENAI_API_KEY"),
            openai_api_type="azure",
            temperature=0.3,
            streaming=True,
        )

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    if prompt := st.chat_input("Votre message"):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            message_placeholder = st.empty()
            full_response = ""

            messages = [HumanMessage(content=m["content"]) if m["role"] == "user" else AIMessage(content=m["content"]) for m in st.session_state.messages]

            if not st.session_state.use_rag:
                st.write_stream(stream_llm_response(llm_stream, messages))
            else:
                st.write_stream(stream_llm_rag_response(llm_stream, messages))


    
