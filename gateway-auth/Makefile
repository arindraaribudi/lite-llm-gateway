BINARY := gateway-auth

.PHONY: build build-all test clean

build:
	go build -o $(BINARY) .

build-all: clean
	mkdir -p dist
	GOOS=darwin  GOARCH=amd64 go build -o dist/$(BINARY)-darwin-amd64 .
	GOOS=darwin  GOARCH=arm64 go build -o dist/$(BINARY)-darwin-arm64 .
	GOOS=linux   GOARCH=amd64 go build -o dist/$(BINARY)-linux-amd64 .
	GOOS=linux   GOARCH=arm64 go build -o dist/$(BINARY)-linux-arm64 .
	GOOS=windows GOARCH=amd64 go build -o dist/$(BINARY)-windows-amd64.exe .

test:
	go test ./... -v

clean:
	rm -f $(BINARY)
	rm -rf dist/
