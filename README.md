# 쇼츠 영상 만들기

한국어 대본에 맞는 클립을 이어 붙여 5~59초, 1080×1920, 30fps의 무음 MP4를 만드는 Windows 앱입니다.

1. Python 3.10 이상을 준비하고 저장소의 파일을 같은 폴더에 내려받습니다.
2. `Start-Shorts.cmd`를 실행합니다. FFmpeg가 필요하면 자동으로 내려받습니다.
3. 대본과 영상 길이를 입력합니다. 기본 소스인 **Pixabay**를 선택한 상태에서 [Pixabay API 문서](https://pixabay.com/api/docs/#api_search_videos)에 로그인해 확인한 키를 앱에 입력합니다. 이미 Pexels 키가 있다면 목록에서 **Pexels**를 선택할 수도 있습니다.
4. **ChatGPT용 요청 복사**를 눌러 ChatGPT에서 장면 JSON을 만들고, 응답을 앱에 붙여 넣습니다.
5. **MP4 만들기**를 누릅니다. 영상 출처는 MP4 옆의 `.sources.txt`에 기록됩니다.

[Ollama](https://docs.ollama.com/windows)를 설치하고 `ollama pull qwen3:4b`를 실행하면 장면 JSON 칸을 비워 두고 자동 제작할 수 있습니다. **내 영상·사진 선택**으로 API 키 없이 편집 기능을 사용할 수도 있습니다.

현재 버전은 Windows 데스크톱 앱입니다. Vercel에서 사용하려면 웹 화면과 웹에서 실행할 영상 처리 방식이 필요합니다.
