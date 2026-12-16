"""Painel autenticado do CRM; integração servidor-servidor com o Yamaha Bot."""
import csv
import io
import json
import os
import re
import unicodedata
import uuid
import zipfile
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from flask import Blueprint, abort, flash, g, make_response, redirect, render_template, request, url_for
from openpyxl import load_workbook

bp = Blueprint('crm_revisoes', __name__, url_prefix='/crm-revisoes')
MAX_CLIENTES = 500
MAX_BYTES = 3 * 1024 * 1024
ROTAS = {'iniciar', 'pausar', 'cancelar'}


class IntegracaoErro(Exception):
    pass


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def bot_api(path, method='GET', dados=None):
    base = os.environ.get('CRM_YAMAHA_BOT_URL', '').strip().rstrip('/')
    token = os.environ.get('CRM_CHAMAMENTO_TOKEN', '')
    destino = urlsplit(base)
    if (len(token) < 32 or destino.scheme != 'https' or not destino.hostname
        or destino.username or destino.password or destino.query or destino.fragment
        or destino.path not in ('', '/')):
        raise IntegracaoErro('Integração ainda não configurada. Configure URL HTTPS e token no servidor.')
    payload = json.dumps(dados, ensure_ascii=False).encode('utf-8') if dados is not None else None
    req = Request(base + '/api/crm-revisoes' + path, data=payload, method=method,
                  headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
                           'Accept': 'application/json'})
    try:
        with build_opener(SemRedirecionamento()).open(req, timeout=12) as resposta:
            raw = resposta.read(2_000_001)
            if len(raw) > 2_000_000:
                raise IntegracaoErro('Resposta do Bot excedeu o limite.')
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError('Resposta inválida')
            return result
    except HTTPError as e:
        if e.code in (400, 409, 413):
            try:
                msg = json.loads(e.read(4096)).get('erro')
                if isinstance(msg, str):
                    raise IntegracaoErro(msg[:300]) from None
            except (ValueError, AttributeError):
                pass
        raise IntegracaoErro('Yamaha Bot recusou a solicitação. Verifique a integração e as permissões.') from None
    except (URLError, TimeoutError, ValueError, OSError):
        raise IntegracaoErro('Yamaha Bot indisponível. Se realizou uma ação, atualize a página antes de repetir.') from None


@bp.before_request
def autorizar():
    # Piloto restrito à administração. Perfis de loja, estoque e consulta não veem dados do CRM.
    if not getattr(g, 'usuario', None) or not g.usuario.administrador:
        abort(403)


@bp.after_request
def sem_cache(response):
    response.headers['Cache-Control'] = 'no-store'
    return response


def normalizar(valor):
    valor = ''.join(c for c in unicodedata.normalize('NFKD', str(valor or ''))
                    if not unicodedata.combining(c))
    return re.sub(r'[^A-Z0-9]+', ' ', valor.upper()).strip()


COLUNAS = {
    'nome': ('NOME', 'NOME DO CLIENTE', 'CLIENTE'),
    'telefone': ('TELEFONE', 'CELULAR DO CLIENTE', 'CELULAR', 'WHATSAPP', 'FONE'),
    'modelo': ('MODELO', 'MODELO DA MOTO', 'MOTO'),
    'periodo': ('PERIODO REVISAO', 'TIPO DA PROXIMA REVISAO', 'REVISAO', 'PERIODO'),
    'cidade': ('CIDADE', 'UNIDADE'),
    'status_envio': ('STATUS ENVIO',),
    'status_retorno': ('STATUS RETORNO', 'RETORNO'),
}


def texto_celula(valor):
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor if valor is not None else '').strip()


def linhas_planilha(upload):
    conteudo = upload.stream.read(MAX_BYTES + 1)
    if not conteudo or len(conteudo) > MAX_BYTES:
        raise ValueError('Arquivo vazio ou superior a 3 MB.')
    nome = (upload.filename or '').lower()
    if nome.endswith('.csv'):
        try:
            conteudo = conteudo.decode('utf-8-sig')
        except UnicodeDecodeError:
            conteudo = conteudo.decode('cp1252')
        try:
            dialect = csv.Sniffer().sniff(conteudo[:4096], delimiters=',;\t')
        except csv.Error:
            dialect = 'excel'
        yield from csv.reader(io.StringIO(conteudo), dialect)
    elif nome.endswith('.xlsx'):
        with zipfile.ZipFile(io.BytesIO(conteudo)) as arquivo:
            if sum(i.file_size for i in arquivo.infolist()) > 20 * 1024 * 1024:
                raise ValueError('Planilha excede o limite descompactado.')
        workbook = load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True)
        try:
            planilha = workbook.active
            if (planilha.max_row or 0) > 5001 or (planilha.max_column or 0) > 100:
                raise ValueError('Planilha deve ter até 5.000 linhas e 100 colunas.')
            yield from planilha.iter_rows(max_col=min(planilha.max_column or 100, 100), values_only=True)
        finally:
            workbook.close()
    else:
        raise ValueError('Selecione um arquivo .xlsx ou .csv.')


def importar_contatos(upload):
    if not upload or not upload.filename:
        raise ValueError('Selecione a planilha de chamamento.')
    rows = linhas_planilha(upload)
    try:
        cabecalhos = [normalizar(x) for x in next(rows, ())]
        mapa = {campo: next((cabecalhos.index(a) for a in aliases if a in cabecalhos), None)
                for campo, aliases in COLUNAS.items()}
        if any(mapa[c] is None for c in ('nome', 'telefone', 'modelo', 'periodo')):
            raise ValueError('Cabeçalhos obrigatórios: NOME, TELEFONE, MODELO e PERIODO_REVISAO.')
        contatos, ignorados = [], 0
        for numero, row in enumerate(rows, 2):
            if numero > 5001:
                raise ValueError('Planilha deve ter até 5.000 linhas.')
            if not any(texto_celula(x) for x in row):
                continue
            item = {k: texto_celula(row[idx]) if idx is not None and idx < len(row) else ''
                    for k, idx in mapa.items()}
            if (normalizar(item.pop('status_envio')) not in ('', 'PENDENTE')
                or normalizar(item.pop('status_retorno')) not in ('', 'AGUARDANDO', 'PENDENTE')):
                ignorados += 1
                continue
            if any(not item[c] for c in ('nome', 'telefone', 'modelo', 'periodo')):
                raise ValueError(f'Linha {numero}: preencha todos os campos obrigatórios.')
            contatos.append(item)
            if len(contatos) > MAX_CLIENTES:
                raise ValueError(f'Limite de {MAX_CLIENTES} clientes elegíveis por campanha.')
        if not contatos:
            raise ValueError('Nenhum contato pendente na planilha.')
        return contatos, ignorados
    finally:
        rows.close()


@bp.get('')
@bp.get('/')
def painel():
    unidade = request.args.get('unidade', '')
    try:
        dados = bot_api('/campanhas' + ('?' + urlencode({'unidade': unidade}) if unidade else ''))
    except IntegracaoErro as e:
        return render_template('crm_revisoes.html', page='crm-revisoes', erro=str(e)), 503
    campanhas = dados.get('campanhas', [])
    totais = {k: sum(c.get(k, 0) for c in campanhas)
              for k in ('total', 'enviados', 'respondidos', 'agendados', 'realizados', 'followups')}
    totais['pendentes'] = sum(c['estados'].get('PENDENTE', 0) for c in campanhas)
    return render_template('crm_revisoes.html', page='crm-revisoes', campanhas=campanhas, totais=totais,
                           bot=dados, unidade=unidade, ident=str(uuid.uuid4()))


@bp.get('/modelo.csv')
def modelo():
    resposta = make_response('\ufeffNOME;TELEFONE;MODELO;PERIODO_REVISAO;CIDADE\r\n')
    resposta.headers['Content-Type'] = 'text/csv; charset=utf-8'
    resposta.headers['Content-Disposition'] = 'attachment; filename=modelo_chamamento.csv'
    return resposta


@bp.post('/campanhas')
def criar():
    ident = request.form.get('ident', '')
    try:
        ident = str(uuid.UUID(ident))
        nome = request.form.get('nome', '').strip()
        unidade = request.form.get('unidade', '').strip()
        if not nome or not unidade or len(nome) > 120:
            raise ValueError('Informe nome da campanha e unidade.')
        if request.form.get('autorizado') != 'sim':
            raise ValueError('Confirme a autorização de contato dos clientes.')
        contatos, ignorados = importar_contatos(request.files.get('arquivo'))
        dados = bot_api('/campanhas', 'POST', dict(id=ident, nome=nome, unidade=unidade,
                    operador=g.usuario.login, autorizado=True, contatos=contatos))
        flash(f'Campanha em rascunho. {ignorados} linha(s) já processada(s) foram ignoradas. Revise os dados antes de iniciar.', 'success')
        return redirect(url_for('.detalhe', ident=dados['id']))
    except (ValueError, csv.Error, zipfile.BadZipFile, IntegracaoErro, OSError) as e:
        flash(str(e)[:300], 'danger')
    except Exception:
        flash('Não foi possível importar a planilha. Verifique o formato e atualize a lista de campanhas antes de repetir.', 'danger')
    return redirect(url_for('.painel'))


@bp.get('/campanhas/<uuid:ident>')
def detalhe(ident):
    try:
        dados = bot_api('/campanhas/' + str(ident))
    except IntegracaoErro as e:
        return render_template('crm_revisoes.html', page='crm-revisoes', erro=str(e)), 503
    campanha = dados['campanha']
    filtro = request.args.get('status', '')
    contatos = [c for c in campanha['contatos'] if not filtro or c['status'] == filtro]
    return render_template('crm_revisoes.html', page='crm-revisoes', campanha=campanha, contatos=contatos,
                           filtro=filtro, bot=dados)


@bp.post('/campanhas/<uuid:ident>/acao')
def acao(ident):
    ação = request.form.get('acao', '')
    if ação not in ROTAS:
        abort(400)
    if ação == 'iniciar' and request.form.get('confirmado') != 'sim':
        flash('Confirme a revisão da lista antes de iniciar os disparos.', 'danger')
        return redirect(url_for('.detalhe', ident=ident))
    try:
        bot_api('/campanhas/' + str(ident) + '/acao', 'POST',
                dict(acao=ação, confirmado=request.form.get('confirmado') == 'sim'))
        flash('Situação da campanha atualizada. Mensagens já em trânsito podem ser concluídas.', 'success')
    except IntegracaoErro as e:
        flash(str(e), 'danger')
    return redirect(url_for('.detalhe', ident=ident))
