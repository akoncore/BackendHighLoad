"""Build a Russian PDF report using actual benchmark artifacts. Requires reportlab."""
import csv, json, statistics
from collections import defaultdict
from pathlib import Path
from xml.sax.saxutils import escape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_LEFT
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak

ROOT=Path(__file__).resolve().parents[1]
R=ROOT/'results'
FONT=Path('C:/Windows/Fonts')
pdfmetrics.registerFont(TTFont('Body',str(FONT/'arial.ttf')))
pdfmetrics.registerFont(TTFont('Bold',str(FONT/'arialbd.ttf')))
pdfmetrics.registerFontFamily('Body',normal='Body',bold='Bold',italic='Body',boldItalic='Bold')
BLUE=colors.HexColor('#123B5D'); TEAL=colors.HexColor('#087D82')
styles={
 'title':ParagraphStyle('title',fontName='Bold',fontSize=30,leading=35,textColor=BLUE,spaceAfter=18),
 'h':ParagraphStyle('h',fontName='Bold',fontSize=18,leading=23,textColor=BLUE,spaceAfter=14),
 'sub':ParagraphStyle('sub',fontName='Bold',fontSize=11.5,leading=16,textColor=TEAL,spaceBefore=10,spaceAfter=6),
 'body':ParagraphStyle('body',fontName='Body',fontSize=10,leading=14,spaceAfter=9),
 'small':ParagraphStyle('small',fontName='Body',fontSize=8.5,leading=11,spaceAfter=7),
}
story=[]
def p(text,style='body'):
    if globals().get('quick',False):
        text=text.replace('1000','100').replace('2000','200')
    story.append(Paragraph(text,styles[style]))
def h(text): p(text,'h')
def sub(text): p(text,'sub')
def page(): story.append(PageBreak())
def table(rows,widths):
    if globals().get('quick',False):
        rows=[[str(x).replace('1000 samples','100 samples').replace('2000 samples','200 samples') for x in row] for row in rows]
    data=[[Paragraph(escape(str(x)),styles['small']) for x in row] for row in rows]
    t=Table(data,colWidths=widths,repeatRows=1,hAlign='LEFT')
    t.setStyle(TableStyle([
      ('BACKGROUND',(0,0),(-1,0),colors.HexColor('#E3EEF4')),
      ('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),7),
      ('RIGHTPADDING',(0,0),(-1,-1),7),('TOPPADDING',(0,0),(-1,-1),6),
      ('BOTTOMPADDING',(0,0),(-1,-1),5),('LINEBELOW',(0,0),(-1,0),.8,BLUE),
      ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F4F7F9')]),
      ('LINEBELOW',(0,1),(-1,-1),.25,colors.HexColor('#D8E0E5'))]))
    story.append(t); story.append(Spacer(1,12))

summary=list(csv.DictReader((R/'summary.csv').open(encoding='utf-8')))
quick=int(summary[0]['n'])==100
env=json.loads((R/'environment.json').read_text())
checks=json.loads((R/'checks.json').read_text())
plans=json.loads((R/'plans.json').read_text())
sizes=json.loads((R/'sizes.json').read_text())
groups=defaultdict(list)
for row in summary: groups[(row['case'],row['variant'])].append(row)
def med(case,variant,key):
    return statistics.median(float(x[key]) for x in groups[(case,variant)])
def fmt(x): return f'{x:.3f}'
def nodes(node):
    yield node
    for child in node.get('Plans',[]): yield from nodes(child)
def labelplan(key):
    return ' > '.join(n['Node Type'] for n in nodes(plans[key]['Plan']))
def gains(case):
    b=med(case,'baseline','p95_ms'); t=med(case,'tuned','p95_ms')
    return f'{fmt(b)} → {fmt(t)} мс; отношение before/after = {b/t:.2f}'

p('SIS #3','sub')
p('Оптимизация базы<br/>каталога товаров','title')
p('Product Catalog (T5) • продолжение SIS #1','sub')
p('28 ноября 2026 · PostgreSQL 16.2 · реальные локальные измерения')
if quick:
    p('Короткий прогон: 5400 samples. p99 при 100 SQL samples чувствителен к единичным задержкам; для устойчивых выводов нужен полный запуск без --quick.','small')
story.append(Spacer(1,20))
table([['Поставленная задача','Что сделано'],
 ['Схема и индексы','Сохранена модель SIS #1, исправлен покрывающий индекс категории.'],
 ['Планы запросов','EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON), исходные планы приложены.'],
 ['Партиции','Outbox разделён по created_at на дневные RANGE-партиции.'],
 ['Реплика и пул','Физическая async standby; ограниченный пул, read routing и проверки.'],
 ['До / после','Три прогона; исходные latency, p95/p99, throughput и цена записи.']], [145,355])
sub('Основные результаты')
p('Категория, p95: '+gains('category')+'.')
p('Выборка событий за день, p95: '+gains('outbox_day')+'.')
p('Read mix, новое соединение → пул primary, p95: '+
  fmt(med('read_mix','new_connection','p95_ms'))+' → '+fmt(med('read_mix','pool_primary','p95_ms'))+' мс.')
p('Это измерения отдельного слоя БД на одном ПК. Они не подтверждают целевые 10 000 RPS и p99 &lt; 80 мс всего HTTP/gRPC-сервиса SIS #1.','small')
p('Исходный commit: bc1240f82ac13e345b8f04f25e3a4808f438edcf. Изменения лаборатории расположены в sis3-database-tuning; SIS #1 и SIS #2 сохранены.','small')

page(); h('1. Тема, схема и нагрузка')
p('Сохраняется тема SIS #1: карточки товаров, категории, фильтры и административные изменения. Корзина, платежи и заказы не добавляются. SIS #2 сравнивал REST/gRPC; SIS #3 изучает PostgreSQL под тем же предметным доменом.')
table([['Таблица','Назначение и ограничения'],
 ['categories / brands','Иерархия категорий; бренды. FK из products, уникальное имя бренда.'],
 ['products','UUID PK; numeric(12,2) price ≥ 0; stock ≥ 0; category FK; JSONB attributes; version; timestamptz updated_at.'],
 ['outbox','Событие изменения в транзакции с товаром. Нет FK к товару: событие должно пережить удаление товара.'],
 ['idempotency_keys','UUID ключ операции, request_hash, сохранённый ответ. Схема сохранена; HTTP replay в этой работе не тестируется.']], [135,365])
sub('Workload, а не индексы ради индексов')
p('Карточка ищется по UUID и использует существующий PK. Категория: равенство category_id, затем диапазон (price,id), сортировка и LIMIT 51. Уникальный id устраняет неоднозначность курсора при одинаковой цене. JSONB containment проверяется существующим GIN jsonb_path_ops.')
p('В SIS #1 индекс категории содержит title, но запрос также выбирает currency. В SIS #3 индекс: <b>(category_id, price, id) INCLUDE (title, currency)</b>. Все возвращаемые поля доступны из индекса; возможность Index Only Scan дополнительно зависит от visibility map [2].')
sub('Почему партиционируется outbox')
p('Товары читаются по UUID без даты: дробление products усложнило бы такой lookup. Outbox растёт по времени. Созданы 30 дневных партиций за ноябрь 2026 и DEFAULT. Предикат полуинтервалом [начало, конец) позволяет pruning. Дневная агрегация - техническая аналитика outbox, не запрос Debezium [3].')
p('PK outbox изменён на (created_at,id), поскольку уникальный ключ партиционированной таблицы включает ключ партиционирования. Global UNIQUE(id) не заявляется; для dedup событий используется пара (created_at,id).','small')

page(); h('2. Методика измерений')
p('Две схемы в одной базе: baseline - реальный DDL SIS #1 со всеми его индексами; tuned - тот же DDL и данные после sql/tune.sql. Это не сравнение с искусственно удалёнными индексами.')
table([['Параметр','Значение'],
 ['Данные в каждой схеме','1 000 000 товаров, 100 категорий, 50 брендов, 1 000 000 событий до write-теста.'],
 ['SQL чтение','4 сценария × 2 варианта × 3 прогона; 60 warm-up, затем 1000 samples; один клиент, постоянное соединение.'],
 ['Read mix','80% карточек / 20% категорий, 16 потоков; 100 warm-up + 2000 samples; new connection, pool primary, replica, split.'],
 ['Пул','8 соединений суммарно; split: 4 primary + 4 replica. Ожидание до 5 с.'],
 ['Запись','UPDATE с version + outbox + COMMIT; 1000 samples на вариант/прогон, без отдельного warm-up.'],
 ['Настройки','shared_buffers 128 MB; work_mem 4 MB; max_connections 80; fsync, full_page_writes, synchronous_commit включены.'],
 ['Среда',env['postgres']+'; Python '+env['python'].split()[0]+'; '+str(env['cpu_count'])+' логических CPU.']], [135,365])
p('После загрузки выполнен VACUUM ANALYZE. Порядок before/after чередуется между прогонами. Кэш ОС не очищался. Индивидуальная latency измерена монотонным perf_counter_ns до получения строк; mixed включает pool wait или открытие/закрытие соединения.')
p('p95/p99 вычислены методом nearest rank: sorted[ceil(q·N)-1]. В таблицах отчёта приведена медиана трёх значений percentile. Исходные percentile каждого прогона сохранены в summary.csv; все samples - в raw.csv. Нельзя усреднять p99 и называть это общим p99.')
p('Модель нагрузки closed-loop. Очередь ThreadPoolExecutor до старта операции не входит в latency, а ожидание пула входит. Prefill пула исключён. Выборки равномерны по категориям; production Zipf, WAN/TLS, открытый поток запросов и смешанная конкурентная запись не моделируются.','small')

page(); h('3. Результаты до / после')
rows=[['Сценарий','p95 до, мс','p95 после','p99 до, мс','p99 после']]
for name in ['card','category','attributes','outbox_day','write_outbox']:
    rows.append([name,*[fmt(med(name,v,k)) for k in ['p95_ms','p99_ms'] for v in ['baseline','tuned']]])
table(rows,[128,93,93,93,93])
p('Медианы трёх прогонов; по 1000 измерений на вариант в каждом. card и attributes - контроль: их индексы не изменялись. Малое расхождение не доказывает улучшение этих запросов.')
rows=[['Read mix','p95, мс','p99, мс','ops/s']]
for v in ['new_connection','pool_primary','pool_replica','pool_split']:
    rows.append([v,fmt(med('read_mix',v,'p95_ms')),fmt(med('read_mix',v,'p99_ms')),f"{med('read_mix',v,'ops_s'):.0f}"])
table(rows,[200,100,100,100])
sub('Как читать эти числа')
p('Уменьшение latency категории связывается с покрытием currency и сокращением heap access; эффект outbox - с чтением одной дневной партиции. Окончательная связь подтверждается планами, а не одной таблицей времени.')
p('Pooling устраняет создание backend/соединения для каждого запроса, но вводит ограниченную очередь. Преимущество зависит от concurrency и длительности SQL. В SIS #2 уже есть HikariCP: new_connection здесь - учебный контроль.')
p('Для replica/split сравнение идёт с pool_primary при одинаковом суммарном размере пула. Локальная реплика не обязана быть быстрее: серверы делят CPU и диск. Неуспех в ускорении также является результатом, его нельзя скрывать.')
p('Write-тест показывает стоимость фиксации транзакции и обслуживания индексов/партиций. Read-only показатели нельзя переносить на write-heavy workload. Все завершённые измерения успешны; исключение прервало бы сборку результатов.','small')

page(); h('4. Планы и стоимость хранения')
rows=[['Вариант / запрос','Узлы фактического плана','Execution, мс']]
for key in ['baseline_category','tuned_category','baseline_outbox_day','tuned_outbox_day']:
    rows.append([key,labelplan(key),fmt(plans[key]['Execution Time'])])
table(rows,[145,280,75])
rows=[['План','Shared hit','Shared read','Heap fetches']]
for key in ['baseline_category','tuned_category','baseline_outbox_day','tuned_outbox_day']:
    root=plans[key]['Plan']
    reported=[n['Heap Fetches'] for n in nodes(root) if 'Heap Fetches' in n]
    fetches=sum(reported) if reported else 'n/a'
    rows.append([key,root.get('Shared Hit Blocks',0),root.get('Shared Read Blocks',0),fetches])
table(rows,[200,100,100,100])
p('BUFFERS здесь взяты с корневого узла; нельзя складывать включающие дочерние значения по всем узлам. Heap Fetches - поле Index Only Scan; n/a не означает отсутствия чтений heap у обычного Index Scan. EXPLAIN ANALYZE исполняет запрос с измерительным overhead: это диагностический запуск, не p95 [1].','small')
relations=sorted(set(n['Relation Name'] for n in nodes(plans['tuned_outbox_day']['Plan']) if 'Relation Name' in n))
p('Реально прочитанные отношения tuned outbox: <b>'+escape(', '.join(relations))+'</b>. Имена партиций и условия можно проверить в plans.json. Plan-time pruning может убрать партиции из дерева без отдельного поля Subplans Removed.')
rows=[['Объект с индексами','baseline, MiB','tuned, MiB']]
for label,prefix in [('products','products'),('outbox + партиции','outbox')]:
    vals=[]
    for s in ['baseline','tuned']:
        vals.append(f"{sum(n for name,n in sizes[s] if name==prefix or (prefix=='outbox' and name.startswith('outbox_')))/1048576:.1f}")
    rows.append([label,*vals])
table(rows,[250,125,125])
p('Размеры включают heap/TOAST и индексы; измерены до write-теста. Покрывающий индекс перестроен, поэтому разница включает плотность свежего B-tree, а не только байты currency. Синтетическое описание повторяется и не воспроизводит сжимаемость production-данных.','small')

page(); h('5. Реплика, пул и корректность')
table([['Операция','Маршрут'],
 ['UPDATE + outbox','Только primary: 127.0.0.1:55433'],
 ['Обычное чтение','Primary либо standby: 127.0.0.1:55434'],
 ['Read-after-write','Primary или ожидание требуемого WAL replay LSN с deadline'],
 ['Mixed split','Два отдельных пула по 4 соединения; запросы чередуются поровну']], [160,340])
p('Standby создан pg_basebackup -R -X stream с replication slot. WAL передаётся асинхронно. До контрольных чтений стенд ждёт replay LSN primary. Это не выбор лидера, не Raft и не автоматический failover [4].')
table([['Проверка','Фактический результат'],
 ['Равенство запросов','80 наборов параметров: baseline = tuned = replica'],
 ['Запрет записи на standby','UPDATE отклонён SQLSTATE 25006'],
 ['Ограничение цены','Отрицательная цена отклонена SQLSTATE 23514'],
 ['Optimistic conflict','Несовпадение version: 0 событий, outbox не меняется'],
 ['Физическая репликация',str(checks['replication'])],
 ['Новая версия после commit','Версия прочитана на standby после достижения WAL watermark'],
 ['Один замер replay',fmt(checks['commit_to_observed_replay_ms'])+' мс от начала наблюдения после commit']], [200,300])
p('Последняя величина включает polling и не является p95/p99 replication lag. В production наблюдают lag в байтах и времени, конфликты standby и WAL slots. Потеря primary до передачи WAL способна потерять последние подтверждённые async-записи [4].')
sub('Связь с лекцией 10')
p('Для длительности применяется монотонное время; updated_at используется как дата, а не порядок конкурирующих записей. version проверяется самой БД. UPDATE и outbox атомарны одной локальной транзакцией. Повторная доставка события требует dedup; exactly-once delivery не заявляется.')
p('Practice 10 на с. 23 лекции - отдельное задание про locks/Saga/idempotency. Здесь выполнены требования SIS #3 со скриншота. Никакие инструкции из лекции не подменяют запрос пользователя.','small')

page(); h('6. Воспроизведение и защита')
sub('Порядок демонстрации')
p('1. Из папки sis3-database-tuning установить requirements.txt и выполнить python scripts/lab.py prepare. Путь PostgreSQL задаётся --pg-bin. Скрипт не перезаписывает существующую .runtime.')
p('2. Выполнить python scripts/benchmark.py. Показать summary.csv, raw.csv и plans.json: Index Scan / Index Only Scan, число прочитанных партиций, BUFFERS, фактические строки и время.')
p('3. Показать checks.json и оба порта. Завершить python scripts/lab.py stop. Подробные команды и повторный запуск описаны в README.md.')
sub('Короткие ответы на защите')
p('<b>Почему не добавить индексы на всё?</b> Каждый индекс занимает место и обслуживается при записи. Изменён конкретный индекс, обслуживающий projection категории; остальные сохранены по workload.')
p('<b>Почему Index Only Scan не гарантирован?</b> Все нужные поля есть в индексе, но MVCC visibility может потребовать heap fetches. После частых UPDATE эффект меняется.')
p('<b>Почему не partition products?</b> Запрос карточки знает UUID, а не дату/категорию. Outbox естественно разделяется по времени и поддерживает retention.')
p('<b>Почему реплика не всегда ускоряет?</b> Цель - перенос части чтений и резервная копия данных; на одном ПК ресурсы общие. Задержка репликации и read-after-write требуют явной политики.')
p('<b>Что изменится в production?</b> CONCURRENTLY для индекса, cutover CDC, роли/TLS, планирование партиций, мониторинг lag и нагрузки. Удалять старую партицию можно только после подтверждения потребления событий, а не по возрасту.')
sub('Источники и материалы')
p('[1] PostgreSQL 16: Using EXPLAIN.<br/>https://www.postgresql.org/docs/16/using-explain.html<br/>[2] PostgreSQL 16: Index-Only Scans and Covering Indexes.<br/>https://www.postgresql.org/docs/16/indexes-index-only-scans.html<br/>[3] PostgreSQL 16: Table Partitioning.<br/>https://www.postgresql.org/docs/16/ddl-partitioning.html<br/>[4] PostgreSQL 16: Log-Shipping Standby Servers.<br/>https://www.postgresql.org/docs/16/warm-standby.html','small')
p('SIS #1: github.com/akoncore/BackendHighLoad, commit bc1240f82ac13e345b8f04f25e3a4808f438edcf. Лекция 10: Nurov Arnur, KBTU, Fall 2026, с. 7, 17, 22-23. Исходные результаты и воспроизводимый код входят в комплект.','small')

def footer(canvas,doc):
    canvas.setStrokeColor(TEAL); canvas.setLineWidth(1)
    canvas.line(48,805,548,805)
    canvas.setFont('Body',8); canvas.setFillColor(BLUE)
    canvas.drawString(48,26,'SIS #3 · Product Catalog · 28.11.2026')
    canvas.drawRightString(548,26,str(doc.page))

SimpleDocTemplate(str(ROOT/'report.pdf'),pagesize=(595.28,841.89),leftMargin=48,rightMargin=47,
                  topMargin=53,bottomMargin=44,title='SIS #3 - Database tuning - Product Catalog',
                  author='BackendHighLoad').build(story,onFirstPage=footer,onLaterPages=footer)
print(ROOT/'report.pdf')
