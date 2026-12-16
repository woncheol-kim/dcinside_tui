import urllib.parse

import requests
from bs4 import BeautifulSoup
from typing import List, Dict, Optional

class DCScraper:
    # Query parameters the app manages itself when building list URLs.
    MANAGED_QUERY_KEYS = {"id", "page", "p", "s_type", "s_keyword", "keyword"}

    # Gallog (갤로그) is a per-user feed of posts across galleries, hosted at
    # https://gallog.dcinside.com/<user>/<section>. Its list markup and
    # pagination (``?p=``) differ from regular gallery boards.
    GALL_LOG_BASE = "https://gallog.dcinside.com"
    GALL_LOG_SECTIONS = {"posting", "comment", "scrap", "guestbook"}

    def __init__(self, gallery_id: str, board_type: str = "mgallery", url: str = ""):
        self.gallery_id = gallery_id
        self.board_type = board_type
        self.section = "posting"
        if board_type == "gallog":
            self.section = self.parse_gallog_section(url)
            self.base_url = f"{self.GALL_LOG_BASE}/{gallery_id}/{self.section}"
        elif board_type == "board":
            self.base_url = "https://gall.dcinside.com/board"
        elif board_type == "mini":
            self.base_url = "https://gall.dcinside.com/mini/board"
        else:
            self.base_url = "https://gall.dcinside.com/mgallery/board"
            
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
        }
        self.gallery_name = ""
        self.extra_params = self.parse_extra_params(url)

    @classmethod
    def parse_extra_params(cls, url: str) -> Dict[str, str]:
        """Return gallery-specific query params from a list URL.

        DCInside list URLs can carry filters such as
        ``exception_mode=recommend`` (개념글). They must be kept so the TUI
        requests the same list the configured URL points at.
        """
        if not url:
            return {}
        parsed = urllib.parse.urlparse(url)
        params = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        return {key: value for key, value in params if key not in cls.MANAGED_QUERY_KEYS}

    @classmethod
    def parse_gallog_section(cls, url: str) -> str:
        """Return the gallog section (posting, comment, …) from a gallog URL."""
        if not url:
            return "posting"
        parts = [part for part in urllib.parse.urlparse(url).path.split("/") if part]
        if len(parts) >= 2 and parts[1] in cls.GALL_LOG_SECTIONS:
            return "/".join(parts[1:])
        return "posting"

    def build_list_url(self, page: int = 1, search_type: str = "", keyword: str = "") -> str:
        """Build a gallery list URL, preserving gallery-specific filters."""
        if self.board_type == "gallog":
            params = {**self.extra_params, "p": page}
            if keyword:
                params["keyword"] = keyword
            return f"{self.base_url}?{urllib.parse.urlencode(params)}"

        params = {"id": self.gallery_id, "page": page, **self.extra_params}
        if search_type and keyword:
            params["s_type"] = search_type
            params["s_keyword"] = keyword
        return f"{self.base_url}/lists/?{urllib.parse.urlencode(params)}"

    @staticmethod
    def parse_url(url: str):
        """Parse DCInside URL and return (gallery_id, board_type)."""
        parsed = urllib.parse.urlparse(url)
        parts = [part for part in parsed.path.split("/") if part]

        # Gallog URLs have no ``id`` query parameter: the user name is the
        # first path segment, e.g. https://gallog.dcinside.com/chatting2082/posting
        if "gallog" in parsed.netloc or (
            len(parts) >= 2 and parts[1] in DCScraper.GALL_LOG_SECTIONS
        ):
            return (parts[0] if parts else ""), "gallog"

        qs = urllib.parse.parse_qs(parsed.query)
        gallery_id = qs.get("id", [""])[0]
        
        board_type = "mgallery"
        if "/mini/board" in parsed.path:
            board_type = "mini"
        elif "/mgallery/board" in parsed.path:
            board_type = "mgallery"
        elif "/board" in parsed.path:
            board_type = "board"
            
        return gallery_id, board_type

    def fetch_gallery_info(self) -> str:
        """Fetch and return gallery name (or gallog nickname)."""
        url = self.build_list_url()
        try:
            response = requests.get(url, headers=self.headers, timeout=10)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, 'html.parser')
            if self.board_type == "gallog":
                nick = soup.select_one('.nick_name')
                name = nick.get_text(strip=True) if nick else self.gallery_id
                self.gallery_name = name
                return name
            title = soup.title.string if soup.title else ""
            name = title.split(" - ")[0].replace(" 갤러리", "").strip() if title else self.gallery_id
            self.gallery_name = name
            return name
        except requests.RequestException:
            return self.gallery_id

    def get_post_list(self, page: int = 1, search_type: str = "", keyword: str = "") -> List[Dict]:
        url = self.build_list_url(page=page, search_type=search_type, keyword=keyword)
        try:
            response = requests.get(url, headers=self.headers, timeout=10)
            response.raise_for_status()
        except requests.RequestException:
            return []

        soup = BeautifulSoup(response.text, 'html.parser')
        if self.board_type == "gallog":
            return self._parse_gallog_posts(soup)

        posts = []
        trs = soup.select('table.gall_list tbody tr.us-post')
        
        for tr in trs:
            gall_num = tr.select_one('.gall_num')
            if not gall_num or not gall_num.text.strip().isdigit():
                continue
            gall_num = gall_num.text.strip()
            
            tit_elem = tr.select_one('.gall_tit a:not(.reply_numbox)')
            if not tit_elem:
                continue
            
            title = tit_elem.text.strip()

            # 말머리 (e.g. 공지, 일반, 질문). Notice posts pinned at the
            # top of a gallery carry the 공지 말머리, so mark them in the
            # title itself to make them stand out in the list (and in the
            # post header, which reuses this title).
            subject_elem = tr.select_one('.gall_subject')
            subject = subject_elem.get_text(strip=True) if subject_elem else ""
            if subject == "공지" and not title.startswith("[공지]"):
                title = f"[공지] {title}"
            
            # Comments count
            reply_elem = tr.select_one('.gall_tit a.reply_numbox .reply_num')
            comments = reply_elem.text.strip() if reply_elem else ""
            
            writer_elem = tr.select_one('.gall_writer')
            writer = writer_elem.get('data-nick', writer_elem.text.strip()) if writer_elem else "Unknown"
            
            date_elem = tr.select_one('.gall_date')
            date = date_elem.get('title', date_elem.text.strip()) if date_elem else ""
            
            count_elem = tr.select_one('.gall_count')
            views = count_elem.text.strip() if count_elem else "0"
            
            recommend_elem = tr.select_one('.gall_recommend')
            recommends = recommend_elem.text.strip() if recommend_elem else "0"
            
            posts.append({
                "id": gall_num,
                "title": title,
                "subject": subject,
                "comments": comments,
                "writer": writer,
                "date": date,
                "views": views,
                "recommends": recommends
            })
            
        return posts

    @staticmethod
    def _parse_gallog_posts(soup) -> List[Dict]:
        """Parse the post list from a gallog page.

        A gallog entry is a post in *some* gallery, so each item keeps its own
        gallery name, real post number and permalink; the gallog-local
        ``data-no`` is used as a unique row key within the feed.
        """
        posts = []
        for li in soup.select('ul.cont_listbox > li'):
            link = li.select_one('.gall_linkbox a.link') or li.select_one('a.link')
            if not link:
                continue
            href = (link.get('href') or '').strip()
            if not href:
                continue
            if href.startswith('//'):
                href = 'https:' + href
            elif href.startswith('/'):
                href = 'https://gall.dcinside.com' + href

            tit_elem = li.select_one('.galltit strong')
            if not tit_elem:
                continue
            title = tit_elem.get_text(' ', strip=True)

            reply_elem = li.select_one('.galltit .comment_num')
            comments = reply_elem.get_text(strip=True).strip('[]') if reply_elem else ''

            gall_elem = li.select_one('.nameday .gall_name')
            gallery = ''
            if gall_elem:
                for icon in gall_elem.select('em'):
                    icon.decompose()
                gallery = gall_elem.get_text(' ', strip=True)

            date_elem = li.select_one('.nameday .date')
            date = date_elem.get_text(strip=True) if date_elem else ''

            query = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            post_no = query.get('no', [''])[0]
            item_no = li.get('data-no') or post_no or href

            posts.append({
                "id": item_no,
                "no": post_no or item_no,
                "title": title,
                "comments": comments,
                "gallery": gallery,
                "date": date,
                "writer": "",
                "views": "",
                "recommends": "",
                "url": href,
            })

        return posts

    def get_post_content(self, post_id: str, url: str = "") -> Optional[Dict]:
        if not url:
            url = f"{self.base_url}/view/?id={self.gallery_id}&no={post_id}"
        elif url.startswith('//'):
            url = 'https:' + url

        # A gallog entry points at a post in another gallery, so the gallery
        # id and post number have to come from that permalink.
        url_query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        gallery_id = url_query.get("id", [self.gallery_id])[0]
        post_no = url_query.get("no", [post_id])[0]
        
        # Need a session to persist cookies if any, though regular requests might work.
        session = requests.Session()
        try:
            response = session.get(url, headers=self.headers, timeout=10)
            response.raise_for_status()
        except requests.RequestException:
            return None

        soup = BeautifulSoup(response.text, 'html.parser')
        
        content_elem = soup.select_one('.write_div')
        if not content_elem:
            return None
            
        # Clean up scripts
        for script in content_elem.select('script'):
            script.decompose()
            
        # Extract images
        for img in content_elem.select('img'):
            src = img.get('data-original') or img.get('src')
            if src:
                if src.startswith('//'):
                    src = 'https:' + src
                elif src.startswith('/'):
                    src = 'https://gall.dcinside.com' + src
                # Use Markdown link syntax
                img.replace_with(f"\n[📷 이미지 보기]({src})\n")
                
        # Extract videos
        for video in content_elem.select('video'):
            source = video.select_one('source')
            src = source.get('src') if source else video.get('src')
            if src:
                if src.startswith('//'):
                    src = 'https:' + src
                video.replace_with(f"\n[🎥 영상/움짤 보기]({src})\n")

        # Extract iframes (youtube etc)
        for iframe in content_elem.select('iframe'):
            src = iframe.get('src')
            if src:
                if src.startswith('//'):
                    src = 'https:' + src
                iframe.replace_with(f"\n[🔗 외부 링크 보기]({src})\n")

        # Extract regular links. Some terminals keep the mouse cursor as an
        # I-beam, so make links visually explicit inside the text itself.
        for anchor in content_elem.select('a[href]'):
            href = anchor.get('href')
            if not href:
                continue
            if href.startswith('//'):
                href = 'https:' + href
            elif href.startswith('/'):
                href = 'https://gall.dcinside.com' + href

            label = anchor.get_text(' ', strip=True) or '링크 열기'
            if label == href:
                label = '링크 열기'
            anchor.replace_with(f"\n[↗ {label}]({href})\n")
                
        content = content_elem.get_text(separator='\n\n', strip=True)
        
        # Fetch comments
        import re
        import json
        e_s_n_o_match = re.search(r'id="e_s_n_o"\s+name="e_s_n_o"\s+value="([^"]+)"', response.text)
        if e_s_n_o_match:
            e_s_n_o = e_s_n_o_match.group(1)
            comment_url = "https://gall.dcinside.com/board/comment/"
            data = {
                "id": gallery_id,
                "no": post_no,
                "cmt_id": gallery_id,
                "cmt_no": post_no,
                "focus_cno": "",
                "focus_pno": "",
                "e_s_n_o": e_s_n_o,
                "client_id": "1", 
                "cpage": "1"
            }
            post_headers = self.headers.copy()
            post_headers["X-Requested-With"] = "XMLHttpRequest"
            try:
                resp = session.post(comment_url, data=data, headers=post_headers, timeout=10)
                cmt_data = json.loads(resp.text)
                if cmt_data and "comments" in cmt_data and cmt_data["comments"]:
                    content += "\n\n---\n### 댓글\n"
                    for cmt in cmt_data["comments"]:
                        if not cmt.get("name"): # skip deleted or empty
                            continue
                        # If depth > 0, it's a reply
                        prefix = "└ " if cmt.get("depth", 0) > 0 else ""
                        name = cmt.get("name", "Unknown")
                        memo = cmt.get("memo", "")
                        
                        if "<" in memo:
                            memo_soup = BeautifulSoup(memo, 'html.parser')
                            for anchor in memo_soup.select('a'):
                                href = anchor.get('href', '')
                                if href.startswith('javascript:'):
                                    anchor.replace_with(anchor.get_text())
                                elif href:
                                    if href.startswith('//'):
                                        href = 'https:' + href
                                    label = anchor.get_text(strip=True) or "링크"
                                    anchor.replace_with(f"[{label}]({href})")
                            for img in memo_soup.select('img'):
                                img.replace_with("[디시콘/이미지]")
                            memo = memo_soup.get_text(separator=' ', strip=True)
                            
                        date = cmt.get("reg_date", "")
                        content += f"{prefix}**{name}** ({date}): {memo}\n\n"
            except Exception:
                pass
        
        return {
            "id": post_id,
            "url": url,
            "content": content
        }
