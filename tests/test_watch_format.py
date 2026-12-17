from bs4 import BeautifulSoup

from jobs import Jobs
from storage import Store
from studio import finish_watch
from watch_format import format_page


def test_web_layout():
    doc = BeautifulSoup(
        """<body><nav>菜单</nav><main><h1>报价</h1><p>正文<br>新段</p>
    <ul><li>北京</li><li>上海</li></ul><table><tr><th>名称</th><th>价格</th></tr>
    <tr><td>一|二</td><td>99</td></tr></table><footer>版权</footer></main></body>""",
        "html.parser",
    )
    text, legacy = format_page(doc, "https://example.org", "body")
    assert "菜单" in legacy and "版权" not in text and "菜单" not in text
    assert "## 报价" in text and "正文\n\n新段" in text
    assert "- 北京\n- 上海" in text and "| 一\\|二 | 99 |" in text


def test_ranks_and_upgrade(tmp_path):
    doc = BeautifulSoup(
        """<body><header>首页</header><main><section><h2>今日热榜</h2><ol>
    <li data-hot-rank="0"><span data-hot-word>头条</span></li>
    <li data-hot-rank="1"><span data-hot-word>第一条</span></li></ol></section>
    <section><h2>财经榜</h2><span data-channel-title-text>财经新闻</span><p>1分钟前</p></section></main></body>""",
        "html.parser",
    )
    url = "https://top.baidu.com/"
    text, legacy = format_page(doc, url, "body")
    assert "### 今日热榜" in text and "1. 第一条" in text and "**置顶**" in text
    assert "### 财经榜" in text and "分钟前" not in text
    store = Store(tmp_path)
    Jobs(store)
    store.db.execute('INSERT INTO watches VALUES(1,?,"body",0,0,?)', (url, legacy))
    job = dict(id=1, sid=1, text="榜单", legacy=legacy)
    finish_watch(store, job, text)
    finish_watch(store, job, text)
    assert not store.rows("SELECT * FROM messages")
    assert store.rows("SELECT baseline FROM watches")[0]["baseline"] == text
    finish_watch(store, job, text.replace("第一条", "新条目"))
    assert store.rows("SELECT previous FROM watch_layout")[0]["previous"] == text
    assert len(store.rows("SELECT * FROM activity_items")) == 1
